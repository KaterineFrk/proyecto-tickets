"""Acceso a datos de solicitudes (SQLAlchemy Core sobre los modelos).

Reglas:
- Toda consulta recibe un TicketScope y filtra por org_id (y por credencial y empresa en
  integraciones). Fuera del ámbito no se distingue "no existe" de "es de otro": None → 404.
- Sin N+1: una lista es UNA consulta (ticket + empresa + responsable con JOIN); un
  detalle son DOS (ticket con sus JOIN, e historial con sus actores).
- Nunca se carga una lista completa: siempre LIMIT limit + 1.

Índices (EXPLAIN verificado en tests/test_query_plans.py):
- Lista por estado y «Mis solicitudes»: ix_tickets_queue / ix_tickets_assignee, ya en el
  orden (priority_rank, created_at, id) → sin filesort.
- Lista de integración: ix_tickets_credential con igualdad en sus 3 columnas; InnoDB
  añade la PK al índice, así que ORDER BY id DESC sale del índice → sin filesort.
- Detalle: PRIMARY (const). Historial: ix_ticket_events_history (ref, sin filesort).
"""

from datetime import datetime

from sqlalchemy import Row, Select, and_, or_, select
from sqlalchemy.orm import Session, aliased

from app.models import (
    ClientCompany,
    IdempotencyKey,
    IntegrationCredential,
    Ticket,
    TicketEvent,
    User,
)
from app.models.ticket import (
    EVENT_CREATED,
    ORIGIN_INTEGRATION,
    ORIGIN_USER,
    PRIORITY_RANK,
    STATUS_PENDING,
    TG_PENDING,
)
from app.tickets.pagination import IdCursor, QueueCursor
from app.tickets.scope import TicketScope

Assignee = aliased(User, name="assignee")
Creator = aliased(User, name="creator")
CreatorCredential = aliased(IntegrationCredential, name="creator_credential")
ActorUser = aliased(User, name="actor_user")
ActorCredential = aliased(IntegrationCredential, name="actor_credential")


# ------------------------------------------------------------------------- listas


def _after_queue_cursor(cursor: QueueCursor):
    """Filas posteriores a la posición del cursor en el orden (rank, created_at, id).

    Forma expandida en lugar de (a, b, c) > (x, y, z): MariaDB no siempre convierte la
    comparación de filas en un rango del índice. El `priority_rank >= :r` redundante
    garantiza un rango sobre el prefijo (org_id, status, priority_rank).
    """
    return and_(
        Ticket.priority_rank >= cursor.priority_rank,
        or_(
            Ticket.priority_rank > cursor.priority_rank,
            and_(
                Ticket.priority_rank == cursor.priority_rank,
                or_(
                    Ticket.created_at > cursor.created_at,
                    and_(Ticket.created_at == cursor.created_at, Ticket.id > cursor.id),
                ),
            ),
        ),
    )


def queue_statement(
    scope: TicketScope,
    *,
    status: str,
    limit: int,
    cursor: QueueCursor | None = None,
    assignee_id: int | None = None,
) -> Select:
    """Lista del panel por estado (o «Mis solicitudes» si se da assignee_id)."""
    assert not scope.is_integration, "las integraciones usan integration_list_statement"
    conditions = [Ticket.org_id == scope.org_id, Ticket.status == status]
    if assignee_id is not None:
        conditions.append(Ticket.assignee_id == assignee_id)
    if cursor is not None:
        conditions.append(_after_queue_cursor(cursor))
    return (
        select(
            Ticket.id,
            Ticket.title,
            Ticket.priority,
            Ticket.priority_rank,
            Ticket.status,
            Ticket.created_at,
            Ticket.tg_sync_status,
            ClientCompany.id.label("company_id"),
            ClientCompany.name.label("company_name"),
            Assignee.id.label("assignee_id"),
            Assignee.full_name.label("assignee_name"),
        )
        .join(ClientCompany, ClientCompany.id == Ticket.client_company_id)
        .outerjoin(Assignee, Assignee.id == Ticket.assignee_id)
        .where(*conditions)
        .order_by(Ticket.priority_rank, Ticket.created_at, Ticket.id)
        .limit(limit + 1)
    )


def integration_list_statement(
    scope: TicketScope, *, limit: int, cursor: IdCursor | None = None
) -> Select:
    """Solo las solicitudes creadas con ESTA credencial, de su empresa, más nuevas primero."""
    assert scope.is_integration
    conditions = [
        Ticket.org_id == scope.org_id,
        Ticket.created_by_credential_id == scope.credential_id,
        Ticket.client_company_id == scope.client_company_id,
    ]
    if cursor is not None:
        conditions.append(Ticket.id < cursor.id)
    return (
        select(
            Ticket.id,
            Ticket.title,
            Ticket.priority,
            Ticket.status,
            Ticket.external_reference,
            Ticket.created_at,
            ClientCompany.id.label("company_id"),
            ClientCompany.name.label("company_name"),
            Assignee.id.label("assignee_id"),
            Assignee.full_name.label("assignee_name"),
        )
        .join(ClientCompany, ClientCompany.id == Ticket.client_company_id)
        .outerjoin(Assignee, Assignee.id == Ticket.assignee_id)
        .where(*conditions)
        .order_by(Ticket.id.desc())
        .limit(limit + 1)
    )


# ------------------------------------------------------------------------ detalle


def _scope_conditions(scope: TicketScope) -> list:
    conditions = [Ticket.org_id == scope.org_id]
    if scope.is_integration:
        conditions += [
            Ticket.created_by_credential_id == scope.credential_id,
            Ticket.client_company_id == scope.client_company_id,
        ]
    return conditions


def detail_statement(scope: TicketScope, ticket_id: int) -> Select:
    return (
        select(
            Ticket.id,
            Ticket.title,
            Ticket.description,
            Ticket.priority,
            Ticket.status,
            Ticket.external_reference,
            Ticket.origin,
            Ticket.created_at,
            Ticket.taken_at,
            Ticket.resolved_at,
            Ticket.resolution_comment,
            Ticket.tg_sync_status,
            Ticket.tg_last_error,
            ClientCompany.id.label("company_id"),
            ClientCompany.name.label("company_name"),
            Assignee.id.label("assignee_id"),
            Assignee.full_name.label("assignee_name"),
            Creator.id.label("creator_user_id"),
            Creator.full_name.label("creator_user_name"),
            CreatorCredential.id.label("creator_credential_id"),
            CreatorCredential.name.label("creator_credential_name"),
        )
        .join(ClientCompany, ClientCompany.id == Ticket.client_company_id)
        .outerjoin(Assignee, Assignee.id == Ticket.assignee_id)
        .outerjoin(Creator, Creator.id == Ticket.created_by_user_id)
        .outerjoin(CreatorCredential, CreatorCredential.id == Ticket.created_by_credential_id)
        .where(Ticket.id == ticket_id, *_scope_conditions(scope))
    )


def history_statement(scope: TicketScope, ticket_id: int) -> Select:
    """Historial en orden cronológico (created_at, id). Solo se llama después de comprobar
    que el ticket está en el ámbito; org_id se repite para usar el índice compuesto."""
    return (
        select(
            TicketEvent.event_type,
            TicketEvent.body,
            TicketEvent.created_at,
            ActorUser.id.label("actor_user_id"),
            ActorUser.full_name.label("actor_user_name"),
            ActorCredential.id.label("actor_credential_id"),
            ActorCredential.name.label("actor_credential_name"),
        )
        .outerjoin(ActorUser, ActorUser.id == TicketEvent.actor_user_id)
        .outerjoin(ActorCredential, ActorCredential.id == TicketEvent.actor_credential_id)
        .where(TicketEvent.org_id == scope.org_id, TicketEvent.ticket_id == ticket_id)
        .order_by(TicketEvent.created_at, TicketEvent.id)
        # Dos índices empiezan por ticket_id: uq_ticket_events_once y este. Solo este
        # entrega el orden (created_at, id); con pocos eventos por ticket el optimizador
        # puede preferir el único y añadir un filesort. La sugerencia fija el plan.
        .with_hint(TicketEvent, "USE INDEX (ix_ticket_events_history)", dialect_name="mysql")
    )


def fetch_detail(db: Session, scope: TicketScope, ticket_id: int) -> tuple[Row, list[Row]] | None:
    ticket = db.execute(detail_statement(scope, ticket_id)).one_or_none()
    if ticket is None:
        return None
    history = list(db.execute(history_statement(scope, ticket_id)).all())
    return ticket, history


# ------------------------------------------------------------------------ escritura


def company_in_org(db: Session, org_id: int, company_id: int) -> bool:
    return db.scalar(
        select(ClientCompany.id).where(ClientCompany.id == company_id, ClientCompany.org_id == org_id)
    ) is not None


def find_idempotency_key(
    db: Session, credential_id: int, request_key: str
) -> tuple[int, str] | None:
    """(ticket_id, payload_hash) de una clave ya usada por esta credencial, o None."""
    row = db.execute(
        select(IdempotencyKey.ticket_id, IdempotencyKey.payload_hash).where(
            IdempotencyKey.credential_id == credential_id,
            IdempotencyKey.request_key == request_key,
        )
    ).one_or_none()
    return (row[0], row[1]) if row else None


def insert_ticket(
    db: Session,
    *,
    org_id: int,
    client_company_id: int,
    title: str,
    description: str,
    priority: str,
    external_reference: str | None,
    now: datetime,
    creator_user_id: int | None = None,
    creator_credential_id: int | None = None,
) -> int:
    """Inserta el ticket (Pendiente, sin responsable, Telegram PENDIENTE) y su evento de
    creación. No confirma: lo hace quien llama, en la misma transacción."""
    ticket = Ticket(
        org_id=org_id,
        client_company_id=client_company_id,
        title=title,
        description=description,
        priority=priority,
        priority_rank=PRIORITY_RANK[priority],
        status=STATUS_PENDING,
        external_reference=external_reference,
        origin=ORIGIN_INTEGRATION if creator_credential_id else ORIGIN_USER,
        created_by_user_id=creator_user_id,
        created_by_credential_id=creator_credential_id,
        created_at=now,
        updated_at=now,
        state_version=1,
        tg_sync_status=TG_PENDING,
    )
    db.add(ticket)
    db.flush()
    db.add(TicketEvent(
        org_id=org_id,
        ticket_id=ticket.id,
        event_type=EVENT_CREATED,
        actor_user_id=creator_user_id,
        actor_credential_id=creator_credential_id,
        created_at=now,
    ))
    db.flush()
    return ticket.id


def insert_idempotency_key(
    db: Session,
    *,
    org_id: int,
    credential_id: int,
    request_key: str,
    payload_hash: str,
    ticket_id: int,
    now: datetime,
) -> None:
    db.add(IdempotencyKey(
        org_id=org_id,
        credential_id=credential_id,
        request_key=request_key,
        payload_hash=payload_hash,
        ticket_id=ticket_id,
        created_at=now,
    ))
    db.flush()
