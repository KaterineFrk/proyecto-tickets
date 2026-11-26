"""Reintento manual de la sincronización de Telegram (alcance.md:46 y :101).

Solo el Administrador, desde el detalle. Orden del reto: ámbito (404) → rol (403) →
estado (409). Se ejecuta dentro de la petición (el Administrador ve el resultado) y
refleja el estado ACTUAL de la solicitud.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Ticket
from app.models.auth import ROLE_ADMIN
from app.models.base import utc_now
from app.models.ticket import TG_SENDING, TG_SYNCED
from app.telegram.clients import TelegramClients
from app.telegram.sync import sync_ticket
from app.tickets import repository
from app.tickets.domain import (
    CONFLICT_SYNC_IN_PROGRESS,
    ActionForbidden,
    Actor,
    TicketConflict,
    TicketNotFound,
)
from app.tickets.scope import TicketScope


def _in_progress() -> TicketConflict:
    return TicketConflict(
        CONFLICT_SYNC_IN_PROGRESS,
        "Ya hay una sincronización en curso para esta solicitud. Espera unos segundos.",
    )


def retry_telegram_sync(
    db: Session, actor: Actor, ticket_id: int, clients: TelegramClients
) -> None:
    if not repository.ticket_in_scope(db, TicketScope(org_id=actor.org_id), ticket_id):
        raise TicketNotFound()
    if actor.role != ROLE_ADMIN:
        raise ActionForbidden()
    row = db.execute(
        select(Ticket.tg_sync_status, Ticket.tg_claim_expires_at)
        .where(Ticket.id == ticket_id, Ticket.org_id == actor.org_id)
    ).one()
    db.rollback()  # la sincronización usa sus propias transacciones cortas

    if row.tg_sync_status == TG_SYNCED:
        return  # ya refleja el estado actual (el CHECK lo garantiza): 200 sin enviar
    if row.tg_sync_status == TG_SENDING and row.tg_claim_expires_at > utc_now():
        raise _in_progress()  # otro Administrador (o la toma) está enviando
    result = sync_ticket(ticket_id, clients)
    if not result.claimed and result.status == TG_SENDING:
        raise _in_progress()  # otro proceso reclamó justo antes
