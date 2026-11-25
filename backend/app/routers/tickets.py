"""Solicitudes desde el panel (sesión de usuario).

Orden de validación del reto: 401 → 404 → 403 → 409. Las dependencias de autenticación
y rol corren antes de validar el cuerpo, así que con JSON bien formado el orden es
401 → 403 → 422. Excepción documentada: un JSON mal formado responde 422 antes que 401,
porque FastAPI lee el JSON antes de resolver las dependencias (no revela ningún dato).
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.auth.dependencies import CurrentUser, require_role
from app.auth.service import AuthenticatedUser
from app.db import get_db
from app.errors import error_responses
from app.models.auth import ROLE_ADMIN, ROLE_AGENT
from app.tickets import service
from app.tickets.pagination import MAX_CURSOR_LENGTH
from app.tickets.schemas import MAX_ID, PanelTicketCreate, PanelTicketDetail, TicketPage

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
        "organización responde 404. Un Agente recibe 403. Devuelve `Location`."
    ),
    responses=error_responses(401, 403, 404, 413, 422, 503),
)
def create_ticket(
    payload: PanelTicketCreate,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(require_role(ROLE_ADMIN))],
    db: DbSession,
) -> PanelTicketDetail:
    detail = service.create_from_panel(db, user, payload)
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
) -> PanelTicketDetail:
    return service.get_panel_detail(db, user, ticket_id)
