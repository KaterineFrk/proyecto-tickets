"""Reglas de solicitudes: crear (panel e integración con idempotencia), listar y detalle.

Transacciones cortas: crear son 3-4 sentencias y un COMMIT, sin nada lento dentro (ni
Telegram, que irá en un bloque posterior después del COMMIT, ni Argon2). Si la base
falla a mitad, la transacción se deshace completa: nunca queda un ticket sin su evento
o sin su llave de idempotencia.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Row
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.service import AuthenticatedUser, IntegrationPrincipal
from app.db import ER_DUP_ENTRY, mysql_error_code, run_write
from app.errors import conflict, not_found
from app.idempotency import payload_hash
from app.models.auth import ROLE_ADMIN
from app.models.base import utc_now
from app.models.ticket import STATUS_IN_PROGRESS, TG_SYNCED
from app.tickets import repository
from app.tickets.pagination import (
    IdCursor,
    QueueCursor,
    decode_id_cursor,
    decode_queue_cursor,
    encode_id_cursor,
    encode_queue_cursor,
)
from app.tickets.schemas import (
    ActorOut,
    CompanyOut,
    EventOut,
    IntegrationTicketCreate,
    IntegrationTicketDetail,
    IntegrationTicketListItem,
    IntegrationTicketPage,
    OriginOut,
    PanelTicketCreate,
    PanelTicketDetail,
    PersonOut,
    TelegramDetailOut,
    TelegramOut,
    TicketListItem,
    TicketPage,
)
from app.tickets.scope import TicketScope, integration_scope, user_scope

IDEMPOTENCY_CONSTRAINT = "uq_idempotency_keys_request"
MINE_CURSOR_KIND = "mias"
INTEGRATION_CURSOR_KIND = "integracion"


def _utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None else None


def _person(person_id: int | None, name: str | None) -> PersonOut | None:
    return PersonOut(id=person_id, full_name=name) if person_id is not None else None


# ------------------------------------------------------------------------- crear


def create_from_panel(
    db: Session, user: AuthenticatedUser, data: PanelTicketCreate, *, simulated_mode: bool = False
) -> PanelTicketDetail:
    """ADMIN: empresa de su organización (otra o inexistente → 404, sin insertar nada)."""

    def work() -> int:
        if not repository.company_in_org(db, user.org_id, data.client_company_id):
            raise not_found()
        return repository.insert_ticket(
            db,
            org_id=user.org_id,
            client_company_id=data.client_company_id,
            title=data.title,
            description=data.description,
            priority=data.priority,
            external_reference=data.external_reference,
            now=utc_now(),
            creator_user_id=user.user_id,
        )

    ticket_id = run_write(db, work)
    return get_panel_detail(db, user, ticket_id, simulated_mode=simulated_mode)


@dataclass(frozen=True)
class IntegrationCreateResult:
    detail: IntegrationTicketDetail
    replayed: bool  # True: misma clave y mismos datos → solicitud existente (200)


def create_from_integration(
    db: Session,
    principal: IntegrationPrincipal,
    request_key: str,
    data: IntegrationTicketCreate,
) -> IntegrationCreateResult:
    """Creación idempotente por (credencial, request_key).

    1. Camino rápido: si la clave ya existe, se compara el hash del payload normalizado:
       igual → devuelve la solicitud existente; distinto → 409.
    2. Si no existe: ticket + evento CREACION + llave en UNA transacción.
    3. Carrera con la misma clave: InnoDB hace esperar el INSERT de la llave hasta el
       COMMIT de la otra petición y luego falla con 1062; se deshace todo (ni ticket ni
       evento) y se vuelve al paso 1 con la llave ya confirmada.
    """
    scope = integration_scope(principal)
    expected_hash = payload_hash(
        title=data.title,
        description=data.description,
        priority=data.priority,
        external_reference=data.external_reference,
    )

    existing = repository.find_idempotency_key(db, principal.credential_id, request_key)
    if existing is not None:
        return _replay(db, scope, existing, expected_hash)

    def work() -> int:
        now = utc_now()
        ticket_id = repository.insert_ticket(
            db,
            org_id=principal.org_id,
            client_company_id=principal.client_company_id,
            title=data.title,
            description=data.description,
            priority=data.priority,
            external_reference=data.external_reference,
            now=now,
            creator_credential_id=principal.credential_id,
        )
        repository.insert_idempotency_key(
            db,
            org_id=principal.org_id,
            credential_id=principal.credential_id,
            request_key=request_key,
            payload_hash=expected_hash,
            ticket_id=ticket_id,
            now=now,
        )
        return ticket_id

    try:
        ticket_id = run_write(db, work)
    except IntegrityError as exc:
        if not _is_duplicate_request_key(exc):
            raise
        # run_write ya deshizo la transacción; la siguiente lectura ve la llave confirmada.
        existing = repository.find_idempotency_key(db, principal.credential_id, request_key)
        if existing is None:  # no debería ocurrir: la otra transacción confirmó la llave
            raise
        return _replay(db, scope, existing, expected_hash)

    detail = _integration_detail_or_404(db, scope, ticket_id)
    return IntegrationCreateResult(detail=detail, replayed=False)


def _is_duplicate_request_key(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    message = str(orig.args[1]) if orig is not None and len(orig.args) > 1 else ""
    return mysql_error_code(exc) == ER_DUP_ENTRY and IDEMPOTENCY_CONSTRAINT in message


def _replay(
    db: Session, scope: TicketScope, existing: tuple[int, str], expected_hash: str
) -> IntegrationCreateResult:
    ticket_id, stored_hash = existing
    if stored_hash != expected_hash:
        raise conflict(
            "clave_reutilizada",
            "El identificador de petición ya se usó con datos diferentes.",
        )
    # Estado ACTUAL de la solicitud (puede estar ya En atención o Resuelta).
    detail = _integration_detail_or_404(db, scope, ticket_id)
    return IntegrationCreateResult(detail=detail, replayed=True)


# ------------------------------------------------------------------------ listar


def _queue_page(rows: list[Row], limit: int, kind: str) -> TicketPage:
    page, more = rows[:limit], len(rows) > limit
    items = [
        TicketListItem(
            id=r.id,
            client_company=CompanyOut(id=r.company_id, name=r.company_name),
            title=r.title,
            priority=r.priority,
            status=r.status,
            assignee=_person(r.assignee_id, r.assignee_name),
            created_at=_utc(r.created_at),
            telegram=TelegramOut(status=r.tg_sync_status, synced=r.tg_sync_status == TG_SYNCED),
        )
        for r in page
    ]
    next_cursor = None
    if more:
        last = page[-1]
        next_cursor = encode_queue_cursor(
            kind, QueueCursor(last.priority_rank, last.created_at, last.id)
        )
    return TicketPage(items=items, next_cursor=next_cursor)


def list_by_status(
    db: Session, user: AuthenticatedUser, status: str, limit: int, cursor: str | None
) -> TicketPage:
    kind = f"estado:{status}"
    position = decode_queue_cursor(kind, cursor) if cursor else None
    stmt = repository.queue_statement(user_scope(user), status=status, limit=limit, cursor=position)
    return _queue_page(list(db.execute(stmt).all()), limit, kind)


def list_mine(
    db: Session, user: AuthenticatedUser, limit: int, cursor: str | None
) -> TicketPage:
    """«Mis solicitudes»: solo las En atención del agente, de cualquier empresa
    (alcance.md: "muestra sus En atención sin restringirlas a un solo cliente")."""
    position = decode_queue_cursor(MINE_CURSOR_KIND, cursor) if cursor else None
    stmt = repository.queue_statement(
        user_scope(user),
        status=STATUS_IN_PROGRESS,
        limit=limit,
        cursor=position,
        assignee_id=user.user_id,
    )
    return _queue_page(list(db.execute(stmt).all()), limit, MINE_CURSOR_KIND)


def list_for_integration(
    db: Session, principal: IntegrationPrincipal, limit: int, cursor: str | None
) -> IntegrationTicketPage:
    position = decode_id_cursor(INTEGRATION_CURSOR_KIND, cursor) if cursor else None
    stmt = repository.integration_list_statement(
        integration_scope(principal), limit=limit, cursor=position
    )
    rows = list(db.execute(stmt).all())
    page, more = rows[:limit], len(rows) > limit
    items = [
        IntegrationTicketListItem(
            id=r.id,
            client_company=CompanyOut(id=r.company_id, name=r.company_name),
            title=r.title,
            priority=r.priority,
            status=r.status,
            assignee=_person(r.assignee_id, r.assignee_name),
            external_reference=r.external_reference,
            created_at=_utc(r.created_at),
        )
        for r in page
    ]
    next_cursor = encode_id_cursor(INTEGRATION_CURSOR_KIND, IdCursor(page[-1].id)) if more else None
    return IntegrationTicketPage(items=items, next_cursor=next_cursor)


# ----------------------------------------------------------------------- detalle


def _detail_fields(ticket: Row, history: list[Row]) -> dict:
    if ticket.creator_credential_id is not None:
        creator = ActorOut(
            kind="CREDENCIAL", id=ticket.creator_credential_id, name=ticket.creator_credential_name
        )
    else:
        creator = ActorOut(kind="USUARIO", id=ticket.creator_user_id, name=ticket.creator_user_name)
    events = []
    for e in history:
        if e.actor_credential_id is not None:
            actor = ActorOut(kind="CREDENCIAL", id=e.actor_credential_id, name=e.actor_credential_name)
        else:
            actor = ActorOut(kind="USUARIO", id=e.actor_user_id, name=e.actor_user_name)
        events.append(
            EventOut(type=e.event_type, actor=actor, body=e.body, created_at=_utc(e.created_at))
        )
    return {
        "id": ticket.id,
        "client_company": CompanyOut(id=ticket.company_id, name=ticket.company_name),
        "title": ticket.title,
        "description": ticket.description,
        "priority": ticket.priority,
        "status": ticket.status,
        "external_reference": ticket.external_reference,
        "origin": OriginOut(type=ticket.origin, creator=creator),
        "assignee": _person(ticket.assignee_id, ticket.assignee_name),
        "created_at": _utc(ticket.created_at),
        "taken_at": _utc(ticket.taken_at),
        "resolved_at": _utc(ticket.resolved_at),
        "resolution_comment": ticket.resolution_comment,
        "history": events,
    }


def get_panel_detail(
    db: Session, user: AuthenticatedUser, ticket_id: int, *, simulated_mode: bool = False
) -> PanelTicketDetail:
    """simulated_mode: TELEGRAM_MODE=simulado (lo decide la ruta con los clientes en uso)."""
    found = repository.fetch_detail(db, user_scope(user), ticket_id)
    if found is None:
        raise not_found()  # inexistente o de otra organización: mismo 404
    ticket, history = found
    telegram = TelegramDetailOut(
        status=ticket.tg_sync_status,
        synced=ticket.tg_sync_status == TG_SYNCED,
        # Solo ADMIN ve el detalle del error (podría incluir la URL con el token del bot).
        last_error=ticket.tg_last_error if user.role == ROLE_ADMIN else None,
        simulated=simulated_mode or bool(ticket.dest_simulated),
    )
    return PanelTicketDetail(**_detail_fields(ticket, history), telegram=telegram)


def _integration_detail_or_404(
    db: Session, scope: TicketScope, ticket_id: int
) -> IntegrationTicketDetail:
    found = repository.fetch_detail(db, scope, ticket_id)
    if found is None:
        raise not_found()  # del panel, de otra credencial o de otra organización: mismo 404
    return IntegrationTicketDetail(**_detail_fields(*found))


def get_integration_detail(
    db: Session, principal: IntegrationPrincipal, ticket_id: int
) -> IntegrationTicketDetail:
    return _integration_detail_or_404(db, integration_scope(principal), ticket_id)
