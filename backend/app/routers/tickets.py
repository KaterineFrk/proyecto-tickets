"""Solicitudes desde el panel (sesión de usuario).

Orden de validación del reto: 401 → 404 → 403 → 409. Las dependencias de autenticación
y rol corren antes de validar el cuerpo, así que con JSON bien formado el orden es
401 → 403 → 422. Excepción documentada: un JSON mal formado responde 422 antes que 401,
porque FastAPI lee el JSON antes de resolver las dependencias (no revela ningún dato).

Acciones (tomar, notas, resolver): el rol y el responsable se revisan en el servicio,
DESPUÉS del ámbito, para respetar 404 antes que 403. Un cuerpo inválido responde 422
antes que 404 (FastAPI lo valida antes del servicio); tampoco revela ningún dato.
"""

from collections.abc import Callable
from typing import Annotated, Literal, TypeVar

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.auth.dependencies import ActionPrincipal, CurrentUser, require_role
from app.auth.service import AuthenticatedUser, IntegrationPrincipal
from app.db import get_db
from app.errors import ApiError, conflict, error_responses, forbidden, not_found
from app.models.auth import ROLE_ADMIN, ROLE_AGENT
from app.telegram.dependencies import Clients, Scheduler
from app.telegram.retry import retry_telegram_sync
from app.telegram.settings import MODE_SIMULATED
from app.tickets import actions, service
from app.tickets.domain import ActionForbidden, Actor, TicketConflict, TicketNotFound
from app.tickets.pagination import MAX_CURSOR_LENGTH
from app.tickets.schemas import (
    MAX_ID,
    NoteCreate,
    PanelTicketCreate,
    PanelTicketDetail,
    ResolveRequest,
    TicketPage,
)

T = TypeVar("T")


def _simulated(clients) -> bool:
    return clients.mode == MODE_SIMULATED

router = APIRouter(prefix="/tickets", tags=["solicitudes (panel)"])

DbSession = Annotated[Session, Depends(get_db)]
Limit = Annotated[int, Query(ge=1, le=50, description="Tamaño de página (1-50).")]
Cursor = Annotated[
    str | None,
    Query(max_length=MAX_CURSOR_LENGTH, description="`next_cursor` de la página anterior."),
]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=PanelTicketDetail,
    summary="Crear solicitud (Administrador)",
    description=(
        "Crea una solicitud Pendiente, sin responsable, con origen USUARIO. La empresa "
        "cliente debe ser de la organización del Administrador: inexistente o de otra "
        "organización responde 404. Un Agente recibe 403. Devuelve `Location`. El aviso de "
        "Telegram se envía después de responder: la creación no depende de Telegram."
    ),
    responses=error_responses(401, 403, 404, 413, 422, 503),
)
def create_ticket(
    payload: PanelTicketCreate,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(require_role(ROLE_ADMIN))],
    db: DbSession,
    background: BackgroundTasks,
    schedule_sync: Scheduler,
    clients: Clients,
) -> PanelTicketDetail:
    detail = service.create_from_panel(db, user, payload, simulated_mode=_simulated(clients))
    schedule_sync(background, detail.id)  # después del COMMIT y de responder
    response.headers["Location"] = f"/tickets/{detail.id}"
    return detail


@router.get(
    "",
    response_model=TicketPage,
    summary="Listar solicitudes por estado",
    description=(
        "Solicitudes de la organización con el estado pedido, en orden prioridad "
        "(Alta, Normal, Baja) → fecha de creación → id ascendente. Paginación por cursor."
    ),
    responses=error_responses(401, 422, 503),
)
def list_tickets(
    user: CurrentUser,
    db: DbSession,
    limit: Limit = 20,
    cursor: Cursor = None,
    estado: Annotated[
        Literal["PENDIENTE", "EN_ATENCION", "RESUELTA"], Query(description="Estado a listar.")
    ] = "PENDIENTE",
) -> TicketPage:
    return service.list_by_status(db, user, estado, limit, cursor)


# Debe declararse antes de /{ticket_id}: si no, "mias" se interpretaría como un id.
@router.get(
    "/mias",
    response_model=TicketPage,
    summary="Mis solicitudes (Agente)",
    description=(
        "Solicitudes En atención del agente autenticado, de cualquier empresa cliente, en "
        "el mismo orden que la cola. Un Administrador recibe 403."
    ),
    responses=error_responses(401, 403, 422, 503),
)
def list_my_tickets(
    user: Annotated[AuthenticatedUser, Depends(require_role(ROLE_AGENT))],
    db: DbSession,
    limit: Limit = 20,
    cursor: Cursor = None,
) -> TicketPage:
    return service.list_mine(db, user, limit, cursor)


@router.get(
    "/{ticket_id}",
    response_model=PanelTicketDetail,
    summary="Detalle de una solicitud con su historial",
    description=(
        "Inexistente o de otra organización: 404. `telegram.last_error` solo se completa "
        "para el Administrador."
    ),
    responses=error_responses(401, 404, 422, 503),
)
def get_ticket(
    ticket_id: Annotated[int, Path(gt=0, le=MAX_ID)],
    user: CurrentUser,
    db: DbSession,
    clients: Clients,
) -> PanelTicketDetail:
    return service.get_panel_detail(db, user, ticket_id, simulated_mode=_simulated(clients))


# ------------------------------------------------------- acciones: tomar, notas, resolver

TicketId = Annotated[int, Path(gt=0, le=MAX_ID)]


def _http_error(exc: Exception) -> ApiError:
    """Traduce las excepciones de dominio (las mismas que usará Telegram) a HTTP."""
    if isinstance(exc, TicketNotFound):
        return not_found()
    if isinstance(exc, ActionForbidden):
        return forbidden()
    if isinstance(exc, TicketConflict):
        data = None
        if exc.assignee is not None:
            data = {"assignee": {"id": exc.assignee[0], "full_name": exc.assignee[1]}}
        return conflict(exc.code, exc.message, data=data)
    raise exc


def _run(action: Callable[[], T]) -> T:
    try:
        return action()
    except (TicketNotFound, ActionForbidden, TicketConflict) as exc:
        raise _http_error(exc) from None


def _user_or_deny(db: Session, principal: AuthenticatedUser | IntegrationPrincipal,
                  ticket_id: int) -> AuthenticatedUser:
    """Una integración no toma, anota ni resuelve: 404 fuera de su ámbito, 403 si es suya."""
    if isinstance(principal, IntegrationPrincipal):
        _run(lambda: actions.deny_integration_action(db, principal, ticket_id))
    assert isinstance(principal, AuthenticatedUser)
    return principal


@router.post(
    "/{ticket_id}/tomar",
    response_model=PanelTicketDetail,
    summary="Tomar una solicitud (Agente)",
    description=(
        "Pendiente → En atención con el agente como responsable y un evento TOMA. Si ya es "
        "del mismo agente: 200 con la asignación actual, sin evento nuevo, y "
        "`Idempotent-Replayed: true`. De otro agente: 409 `ya_tomada` con "
        "`error.data.assignee`. Resuelta: 409 `ya_resuelta`. Administrador: 403. "
        "Credencial de integración válida: 404 fuera de su ámbito, 403 si es suya."
    ),
    responses=error_responses(401, 403, 404, 409, 429, 503),
)
def take_ticket(
    ticket_id: TicketId,
    principal: ActionPrincipal,
    response: Response,
    db: DbSession,
    background: BackgroundTasks,
    schedule_sync: Scheduler,
    clients: Clients,
) -> PanelTicketDetail:
    user = _user_or_deny(db, principal, ticket_id)
    result = _run(lambda: actions.take_ticket(db, Actor.from_user(user), ticket_id))
    if result.outcome == "YA_ERA_TUYA":
        response.headers["Idempotent-Replayed"] = "true"
    else:
        schedule_sync(background, ticket_id)  # "Tomado por …" y sin botón
    return service.get_panel_detail(db, user, ticket_id, simulated_mode=_simulated(clients))


@router.post(
    "/{ticket_id}/notas",
    status_code=status.HTTP_201_CREATED,
    response_model=PanelTicketDetail,
    summary="Agregar una nota de avance (responsable)",
    description=(
        "Solo el responsable, solo En atención. No cambia el estado. Otro usuario (o una "
        "Pendiente, que no tiene responsable): 403. Resuelta: 409 `no_admite_notas`."
    ),
    responses=error_responses(401, 403, 404, 409, 413, 422, 429, 503),
)
def add_note(
    ticket_id: TicketId,
    payload: NoteCreate,
    principal: ActionPrincipal,
    db: DbSession,
    clients: Clients,
) -> PanelTicketDetail:
    user = _user_or_deny(db, principal, ticket_id)
    _run(lambda: actions.add_note(db, Actor.from_user(user), ticket_id, payload.body))
    return service.get_panel_detail(db, user, ticket_id, simulated_mode=_simulated(clients))


@router.post(
    "/{ticket_id}/resolver",
    response_model=PanelTicketDetail,
    summary="Resolver una solicitud (responsable)",
    description=(
        "Solo el responsable de una En atención. Repetir con el mismo comentario (tras "
        "recortar espacios): 200 con el resultado existente y `Idempotent-Replayed: true`. "
        "Con otro comentario: 409 `resolucion_distinta` (se conserva el original)."
    ),
    responses=error_responses(401, 403, 404, 409, 413, 422, 429, 503),
)
def resolve_ticket(
    ticket_id: TicketId,
    payload: ResolveRequest,
    principal: ActionPrincipal,
    response: Response,
    db: DbSession,
    background: BackgroundTasks,
    schedule_sync: Scheduler,
    clients: Clients,
) -> PanelTicketDetail:
    user = _user_or_deny(db, principal, ticket_id)
    result = _run(lambda: actions.resolve_ticket(db, Actor.from_user(user), ticket_id,
                                                 payload.comment))
    if result.outcome == "YA_RESUELTA_IGUAL":
        response.headers["Idempotent-Replayed"] = "true"
    else:
        schedule_sync(background, ticket_id)  # "Resuelta" y sin botón
    return service.get_panel_detail(db, user, ticket_id, simulated_mode=_simulated(clients))


@router.post(
    "/{ticket_id}/telegram/reintentar",
    response_model=PanelTicketDetail,
    summary="Reintentar la sincronización con Telegram (Administrador)",
    description=(
        "Refleja en Telegram el estado ACTUAL de la solicitud. Se ejecuta dentro de la "
        "petición y responde 200 con `telegram` (status, synced, simulated, last_error) "
        "aunque Telegram vuelva a fallar. Si ya está sincronizada: 200 sin enviar nada. "
        "Agente: 403. Otro Administrador enviando en este momento: 409 "
        "`sincronizacion_en_curso`. Credencial de integración válida: 404 fuera de su "
        "ámbito, 403 si es suya."
    ),
    responses=error_responses(401, 403, 404, 409, 429, 503),
)
def retry_telegram(
    ticket_id: TicketId, principal: ActionPrincipal, db: DbSession, clients: Clients
) -> PanelTicketDetail:
    user = _user_or_deny(db, principal, ticket_id)
    _run(lambda: retry_telegram_sync(db, Actor.from_user(user), ticket_id, clients))
    return service.get_panel_detail(db, user, ticket_id, simulated_mode=_simulated(clients))
