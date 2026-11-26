"""Botón Tomar de Telegram.

Validaciones, en orden (alcance.md:91: "La toma valida vínculo, usuario activo,
organización, destino y solicitud"):
1. Forma: callback_query con message (no inline) y data "tomar:<id>".
2. Destino: message.chat.id debe ser un destino registrado; su org_id manda.
3. Vínculo: from.id en telegram_links, usuario ACTIVO y de la MISMA organización del destino.
   Ser miembro del grupo o tener cierto nombre de usuario no da permiso.
4. Solicitud: la misma take_ticket del panel (ámbito, rol AGENTE y estado).

Cualquier rechazo de 1-4 (y ticket inexistente o de otra organización, o un Administrador)
responde lo mismo, "No autorizado.", sin tocar la base ni revelar datos (alcance.md:97).
Un callback repetido o un botón antiguo no cambia el responsable ni duplica el historial.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import TelegramDestination, TelegramLink, User
from app.tickets.actions import take_ticket
from app.tickets.domain import (
    CONFLICT_RESOLVED,
    CONFLICT_TAKEN,
    ActionForbidden,
    Actor,
    TicketConflict,
    TicketNotFound,
)
from app.telegram.client import TelegramClient, TelegramError
from app.telegram.clients import TelegramClients
from app.telegram.messages import parse_callback_data, render
from app.telegram.redact import safe_error
from app.telegram.sync import load_snapshot, sync_ticket

logger = logging.getLogger("app.telegram")

SessionFactory = Callable[[], Session]

NOT_AUTHORIZED = "No autorizado."


# ------------------------------------------------- forma del update (validación estricta)


class _Chat(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int


class _Message(BaseModel):
    model_config = ConfigDict(extra="ignore")
    message_id: int
    chat: _Chat


class _User(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int


class _CallbackQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(max_length=128)
    from_: _User = Field(alias="from")
    message: _Message | None = None  # None en callbacks de modo inline: se rechazan
    data: str | None = Field(default=None, max_length=64)  # límite de Telegram


@dataclass(frozen=True)
class CallbackOutcome:
    answer: str
    ticket_id: int | None = None
    took: bool = False


def _resolve_actor(db: Session, tg_user_id: int, chat_id: int) -> Actor | None:
    """Vínculo + usuario activo + destino de la MISMA organización, en una consulta."""
    row = db.execute(
        select(User.id, User.org_id, User.role, User.full_name)
        .join(TelegramLink, and_(TelegramLink.user_id == User.id,
                                 TelegramLink.org_id == User.org_id))
        .join(TelegramDestination, TelegramDestination.org_id == User.org_id)
        .where(
            TelegramLink.tg_user_id == tg_user_id,
            TelegramDestination.chat_id == chat_id,
            User.is_active.is_(True),
        )
    ).one_or_none()
    if row is None:
        return None
    return Actor(user_id=row.id, org_id=row.org_id, role=row.role, full_name=row.full_name)


def _answer(client: TelegramClient, callback_id: str, text: str) -> None:
    try:
        client.answer_callback_query(callback_id, text)
    except TelegramError as error:  # p. ej. "query is too old" tras un reinicio: se ignora
        logger.info("answerCallbackQuery falló: %s", safe_error(error.description))


def _edit_callback_message(
    client: TelegramClient, session_factory: SessionFactory, ticket_id: int,
    chat_id: int, message_id: int,
) -> None:
    """El callback vino de un mensaje distinto al guardado (duplicado o botón antiguo):
    también se edita ese mensaje con el estado actual. Mejor esfuerzo; no se guarda."""
    with session_factory() as db:
        snap = load_snapshot(db, ticket_id)
    if snap is None or (snap.tg_chat_id, snap.tg_message_id) == (chat_id, message_id):
        return
    text, buttons = render(snap.view)
    try:
        client.edit_message_text(chat_id, message_id, text, buttons)
    except TelegramError as error:
        if not error.is_not_modified:
            logger.info("No se pudo editar el mensaje del callback: %s",
                        safe_error(error.description))


def handle_callback(
    update: dict[str, Any],
    *,
    reply_client: TelegramClient,
    clients: TelegramClients,
    session_factory: SessionFactory = SessionLocal,
) -> CallbackOutcome | None:
    """Procesa un callback_query. reply_client es el cliente por el que llegó (responde y
    edita el mensaje del callback); la sincronización elige cliente según el destino."""
    raw = update.get("callback_query")
    if not isinstance(raw, dict):
        return None  # no es un callback: se ignora
    try:
        callback = _CallbackQuery.model_validate(raw)
    except ValidationError:
        callback_id = raw.get("id")
        if isinstance(callback_id, str) and len(callback_id) <= 128:
            _answer(reply_client, callback_id, NOT_AUTHORIZED)
        logger.info("Callback de Telegram mal formado: ignorado")
        return CallbackOutcome(NOT_AUTHORIZED)

    ticket_id = parse_callback_data(callback.data or "")
    if callback.message is None or ticket_id is None:
        _answer(reply_client, callback.id, NOT_AUTHORIZED)
        return CallbackOutcome(NOT_AUTHORIZED)
    chat_id, message_id = callback.message.chat.id, callback.message.message_id

    with session_factory() as db:
        actor = _resolve_actor(db, callback.from_.id, chat_id)
        if actor is None:
            logger.info("Callback rechazado: vínculo, usuario o destino no autorizado")
            _answer(reply_client, callback.id, NOT_AUTHORIZED)
            return CallbackOutcome(NOT_AUTHORIZED)
        try:
            result = take_ticket(db, actor, ticket_id)  # la MISMA función que el panel
        except (TicketNotFound, ActionForbidden):
            outcome = CallbackOutcome(NOT_AUTHORIZED)
        except TicketConflict as conflict:
            if conflict.code == CONFLICT_TAKEN and conflict.assignee is not None:
                outcome = CallbackOutcome(f"Ya la tomó {conflict.assignee[1]}.", ticket_id)
            elif conflict.code == CONFLICT_RESOLVED:
                outcome = CallbackOutcome("La solicitud ya está resuelta.", ticket_id)
            else:
                outcome = CallbackOutcome(NOT_AUTHORIZED)
        else:
            if result.outcome == "TOMADA":
                outcome = CallbackOutcome(f"Tomaste la solicitud #{ticket_id}.", ticket_id, took=True)
            else:
                outcome = CallbackOutcome("Ya la tenías asignada.", ticket_id)

    _answer(reply_client, callback.id, outcome.answer)
    if outcome.ticket_id is None:
        return outcome
    # Después del COMMIT de la toma: sincronizar el mensaje guardado y, si el callback vino
    # de otro mensaje, editar también ese.
    try:
        sync_ticket(outcome.ticket_id, clients, session_factory=session_factory)
    except Exception:  # noqa: BLE001 - la toma ya quedó guardada
        logger.exception("Error al sincronizar tras el callback ticket=%s", outcome.ticket_id)
    _edit_callback_message(reply_client, session_factory, outcome.ticket_id, chat_id, message_id)
    return outcome
