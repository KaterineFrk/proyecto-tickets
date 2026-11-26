"""Sincronización del aviso de Telegram con el estado actual (docs/modelo-datos.md §5.4).

Una sola función, sync_ticket, para el aviso al crear, la toma (panel y Telegram), la
resolución y el reintento manual. Cuatro pasos, cada uno en su propia transacción corta y
NUNCA con una transacción abierta durante la llamada de red:

1. Reclamo: UPDATE condicional → ENVIANDO con tg_claim_token y vencimiento (60 s). Solo un
   proceso puede enviar a la vez; si se cae, el reclamo vence y otro puede retomarlo.
2. Foto: se lee el estado ACTUAL (v = state_version) y el destino.
3. Red: sendMessage si no hay mensaje guardado (o es de otro chat); si no, editMessageText.
4. Cierre, solo si el reclamo sigue siendo propio: SINCRONIZADO si state_version = v, o
   PENDIENTE si el estado cambió durante el envío (en ese caso se repite una vez); FALLIDO
   con tg_last_error (sin token) si Telegram falló.

Timeout con resultado incierto en sendMessage: FALLIDO sin tg_message_id; el reintento
envía otro mensaje. Puede duplicarse en el chat, nunca en la base.
"""

import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, case, or_, select, update
from sqlalchemy.orm import Session, aliased

from app.config import get_settings
from app.db import SessionLocal
from app.models import ClientCompany, TelegramDestination, Ticket, User
from app.models.base import utc_now
from app.models.ticket import TG_FAILED, TG_PENDING, TG_SENDING, TG_SYNCED
from app.telegram.client import TelegramError
from app.telegram.clients import TelegramClients
from app.telegram.messages import TicketView, render
from app.telegram.redact import safe_error

logger = logging.getLogger("app.telegram")

SessionFactory = Callable[[], Session]

NO_DESTINATION = "La organización no tiene un destino de Telegram configurado."


@dataclass(frozen=True)
class Snapshot:
    view: TicketView
    state_version: int
    tg_chat_id: int | None
    tg_message_id: int | None
    dest_chat_id: int | None
    dest_simulated: bool


@dataclass(frozen=True)
class SyncResult:
    claimed: bool  # False: otro proceso está enviando o ya estaba sincronizado
    status: str | None = None  # tg_sync_status al terminar


def describe_error(error: TelegramError) -> str:
    """Mensaje para tg_last_error: propio, sin URL, y además pasado por safe_error."""
    if error.kind == "red":
        text = "Error de red al contactar a Telegram; el mensaje no se envió."
    elif error.kind == "timeout":
        text = ("Telegram no respondió a tiempo: no se sabe si recibió el mensaje. "
                "Reintentar puede duplicarlo en el chat.")
    elif error.retry_after:
        text = f"Telegram limitó los envíos; reintenta en {int(error.retry_after)} s."
    elif error.kind == "api":
        text = f"Telegram respondió {error.status or 'con error'}: {error.description}"
    else:
        text = "Respuesta inválida de Telegram."
    return safe_error(text)


# ----------------------------------------------------------------------- consultas


def load_snapshot(db: Session, ticket_id: int) -> Snapshot | None:
    assignee = aliased(User)
    row = db.execute(
        select(
            Ticket.id, Ticket.title, Ticket.priority, Ticket.status, Ticket.state_version,
            Ticket.tg_chat_id, Ticket.tg_message_id,
            ClientCompany.name.label("company_name"),
            assignee.full_name.label("assignee_name"),
            TelegramDestination.chat_id.label("dest_chat_id"),
            TelegramDestination.is_simulated.label("dest_simulated"),
        )
        .join(ClientCompany, ClientCompany.id == Ticket.client_company_id)
        .outerjoin(assignee, assignee.id == Ticket.assignee_id)
        .outerjoin(TelegramDestination, TelegramDestination.org_id == Ticket.org_id)
        .where(Ticket.id == ticket_id)
    ).one_or_none()
    if row is None:
        return None
    view = TicketView(id=row.id, company_name=row.company_name, title=row.title,
                      priority=row.priority, status=row.status, assignee_name=row.assignee_name)
    return Snapshot(view=view, state_version=row.state_version, tg_chat_id=row.tg_chat_id,
                    tg_message_id=row.tg_message_id, dest_chat_id=row.dest_chat_id,
                    dest_simulated=bool(row.dest_simulated))


def _claim(db: Session, ticket_id: int, token: str, now: datetime) -> bool:
    claim_until = now + timedelta(seconds=get_settings().telegram_claim_seconds)
    result = db.execute(
        update(Ticket)
        .where(
            Ticket.id == ticket_id,
            or_(
                Ticket.tg_sync_status.in_([TG_PENDING, TG_FAILED]),
                and_(Ticket.tg_sync_status == TG_SENDING, Ticket.tg_claim_expires_at < now),
            ),
        )
        .values(tg_sync_status=TG_SENDING, tg_claim_token=token, tg_claim_expires_at=claim_until)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return result.rowcount == 1


def _close_success(db: Session, ticket_id: int, token: str, version: int,
                   chat_id: int, message_id: int) -> None:
    db.execute(
        update(Ticket)
        .where(Ticket.id == ticket_id, Ticket.tg_claim_token == token)
        .values(
            # Si el estado cambió durante el envío, el mensaje ya no lo refleja: PENDIENTE.
            tg_sync_status=case((Ticket.state_version == version, TG_SYNCED), else_=TG_PENDING),
            tg_synced_version=version,
            tg_chat_id=chat_id,
            tg_message_id=message_id,
            tg_last_error=None,
            tg_claim_token=None,
            tg_claim_expires_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    db.commit()


def _close_failure(db: Session, ticket_id: int, token: str, error_text: str) -> None:
    db.execute(
        update(Ticket)
        .where(Ticket.id == ticket_id, Ticket.tg_claim_token == token)
        .values(tg_sync_status=TG_FAILED, tg_last_error=error_text,
                tg_claim_token=None, tg_claim_expires_at=None)
        .execution_options(synchronize_session=False)
    )
    db.commit()


def _current_status(db: Session, ticket_id: int) -> str | None:
    db.rollback()  # foto nueva
    return db.scalar(select(Ticket.tg_sync_status).where(Ticket.id == ticket_id))


# ---------------------------------------------------------------------- envío


def _deliver(clients: TelegramClients, snap: Snapshot) -> tuple[int, int]:
    """Llamada de red (sin transacción abierta). Devuelve (chat_id, message_id)."""
    assert snap.dest_chat_id is not None
    client = clients.for_destination(snap.dest_simulated)
    text, buttons = render(snap.view)
    chat_id = snap.dest_chat_id
    if snap.tg_message_id is None or snap.tg_chat_id != chat_id:
        return chat_id, client.send_message(chat_id, text, buttons)
    try:
        client.edit_message_text(chat_id, snap.tg_message_id, text, buttons)
    except TelegramError as error:
        if error.is_not_modified:  # ya mostraba esto: éxito
            return chat_id, snap.tg_message_id
        if error.is_message_not_found:  # el mensaje se borró: se envía uno nuevo
            return chat_id, client.send_message(chat_id, text, buttons)
        raise
    return chat_id, snap.tg_message_id


def sync_ticket(
    ticket_id: int,
    clients: TelegramClients,
    *,
    session_factory: SessionFactory = SessionLocal,
    max_passes: int = 2,
) -> SyncResult:
    status: str | None = None
    with session_factory() as db:
        for _ in range(max_passes):
            token = secrets.token_hex(16)
            if not _claim(db, ticket_id, token, utc_now()):
                return SyncResult(claimed=status is not None, status=status or _current_status(db, ticket_id))

            snap = load_snapshot(db, ticket_id)
            db.rollback()  # cerrar la transacción de lectura ANTES de la red
            if snap is None:
                return SyncResult(claimed=True, status=None)
            if snap.dest_chat_id is None:
                _close_failure(db, ticket_id, token, NO_DESTINATION)
                return SyncResult(claimed=True, status=TG_FAILED)

            try:
                chat_id, message_id = _deliver(clients, snap)
            except TelegramError as error:
                text = describe_error(error)
                logger.warning("Sincronización de Telegram fallida ticket=%s: %s", ticket_id, text)
                _close_failure(db, ticket_id, token, text)
                return SyncResult(claimed=True, status=TG_FAILED)
            except Exception:  # noqa: BLE001 - nunca dejar el reclamo colgado por un error propio
                logger.exception("Error inesperado al sincronizar ticket=%s", ticket_id)
                _close_failure(db, ticket_id, token, "Error inesperado al sincronizar con Telegram.")
                return SyncResult(claimed=True, status=TG_FAILED)

            _close_success(db, ticket_id, token, snap.state_version, chat_id, message_id)
            status = _current_status(db, ticket_id)
            if status != TG_PENDING:  # SINCRONIZADO (o el reclamo ya no era propio)
                return SyncResult(claimed=True, status=status)
            # PENDIENTE: el estado cambió durante el envío; se repite una vez.
    return SyncResult(claimed=True, status=status)


def sync_in_background(ticket_id: int, clients: TelegramClients) -> None:
    """Tarea de BackgroundTasks tras el COMMIT. Nunca propaga errores: el ticket ya está
    guardado (alcance.md:99) y, si algo falla, queda pendiente para el reintento manual."""
    try:
        sync_ticket(ticket_id, clients)
    except Exception:  # noqa: BLE001
        logger.exception("Error al sincronizar en segundo plano ticket=%s", ticket_id)
