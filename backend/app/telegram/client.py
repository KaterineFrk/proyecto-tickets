"""Clientes de la Bot API de Telegram.

- TelegramClient: interfaz común (la usan la sincronización, los callbacks y el poller).
- HttpTelegramClient: Telegram real con httpx (solo en TELEGRAM_MODE=conectado).
- SimulatedTelegramClient: no toca la red; para destinos is_simulated (Vertex) y para
  TELEGRAM_MODE=simulado. Las pruebas usan además un cliente falso (tests/fake_telegram.py).

Ningún error de este módulo contiene la URL ni el token: los fallos de httpx se convierten
en TelegramError con un mensaje propio, y se lanzan "from None" para no arrastrar la
excepción original (que sí lleva la URL) a las trazas.
"""

import itertools
import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

logger = logging.getLogger("app.telegram")

ErrorKind = Literal["red", "timeout", "api", "respuesta"]


@dataclass(frozen=True)
class Button:
    text: str
    callback_data: str


class TelegramError(Exception):
    """Fallo al hablar con Telegram.

    kind:
    - "red": no se pudo conectar; el mensaje NO llegó.
    - "timeout": se envió (o pudo enviarse) y no hubo respuesta; resultado incierto.
    - "api": Telegram respondió con error (status, description, retry_after en 429).
    - "respuesta": respuesta ilegible.
    """

    def __init__(
        self,
        kind: ErrorKind,
        description: str,
        *,
        status: int | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(description)
        self.kind = kind
        self.description = description
        self.status = status
        self.retry_after = retry_after

    @property
    def is_not_modified(self) -> bool:
        return self.kind == "api" and "message is not modified" in self.description.lower()

    @property
    def is_message_not_found(self) -> bool:
        return self.kind == "api" and "message to edit not found" in self.description.lower()


class TelegramClient(Protocol):
    simulated: bool

    def send_message(self, chat_id: int, text: str, buttons: list[Button]) -> int: ...

    def edit_message_text(
        self, chat_id: int, message_id: int, text: str, buttons: list[Button]
    ) -> None: ...

    def answer_callback_query(self, callback_query_id: str, text: str) -> None: ...

    def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]: ...

    def delete_webhook(self) -> None: ...

    def get_me(self) -> dict[str, Any]: ...


def _keyboard(buttons: list[Button]) -> dict[str, Any]:
    # Teclado vacío = se retira el botón Tomar al editar.
    return {"inline_keyboard": [[{"text": b.text, "callback_data": b.callback_data}
                                 for b in buttons]] if buttons else []}


class HttpTelegramClient:
    simulated = False

    def __init__(self, token: str, *, connect_timeout: float, read_timeout: float) -> None:
        self._read_timeout = read_timeout
        self._timeout = httpx.Timeout(read_timeout, connect=connect_timeout)
        self._http = httpx.Client(
            base_url=f"https://api.telegram.org/bot{token}/", timeout=self._timeout
        )

    def _call(self, method: str, payload: dict[str, Any], *, read_timeout: float | None = None):
        timeout = self._timeout if read_timeout is None else httpx.Timeout(
            read_timeout, connect=self._timeout.connect
        )
        try:
            response = self._http.post(method, json=payload, timeout=timeout)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise TelegramError("red", "No se pudo conectar con Telegram.") from None
        except httpx.TimeoutException:
            raise TelegramError(
                "timeout", "Telegram no respondió a tiempo; el resultado es incierto."
            ) from None
        except httpx.HTTPError:
            raise TelegramError("red", "Error de red al contactar a Telegram.") from None
        try:
            body = response.json()
        except ValueError:
            raise TelegramError(
                "respuesta", "Respuesta ilegible de Telegram.", status=response.status_code
            ) from None
        if not isinstance(body, dict) or not body.get("ok"):
            body = body if isinstance(body, dict) else {}
            parameters = body.get("parameters") or {}
            raise TelegramError(
                "api",
                str(body.get("description") or "Error de Telegram."),
                status=body.get("error_code") or response.status_code,
                retry_after=parameters.get("retry_after"),
            )
        return body.get("result")

    def send_message(self, chat_id: int, text: str, buttons: list[Button]) -> int:
        result = self._call("sendMessage", {
            "chat_id": chat_id, "text": text, "reply_markup": _keyboard(buttons),
        })  # sin parse_mode: texto plano, nada del título se interpreta como marcado
        try:
            return int(result["message_id"])
        except (TypeError, KeyError, ValueError):
            raise TelegramError("respuesta", "Telegram no devolvió message_id.") from None

    def edit_message_text(
        self, chat_id: int, message_id: int, text: str, buttons: list[Button]
    ) -> None:
        self._call("editMessageText", {
            "chat_id": chat_id, "message_id": message_id, "text": text,
            "reply_markup": _keyboard(buttons),
        })

    def answer_callback_query(self, callback_query_id: str, text: str) -> None:
        self._call("answerCallbackQuery", {"callback_query_id": callback_query_id,
                                           "text": text[:200]})

    def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        result = self._call("getUpdates", payload, read_timeout=timeout + self._read_timeout)
        return result if isinstance(result, list) else []

    def delete_webhook(self) -> None:
        # Con un webhook activo getUpdates falla. No se descartan los pendientes (decisión 6).
        self._call("deleteWebhook", {"drop_pending_updates": False})

    def get_me(self) -> dict[str, Any]:
        result = self._call("getMe", {})
        return result if isinstance(result, dict) else {}


@dataclass
class SimulatedTelegramClient:
    """No toca la red. Registra lo que "enviaría" y devuelve ids ficticios."""

    simulated: bool = True
    sent: list[dict[str, Any]] = field(default_factory=list)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(900_000_001))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def send_message(self, chat_id: int, text: str, buttons: list[Button]) -> int:
        with self._lock:
            message_id = next(self._ids)
            self.sent.append({"method": "sendMessage", "chat_id": chat_id,
                              "message_id": message_id, "text": text})
        logger.info("Telegram simulado: sendMessage chat=%s message_id=%s", chat_id, message_id)
        return message_id

    def edit_message_text(
        self, chat_id: int, message_id: int, text: str, buttons: list[Button]
    ) -> None:
        with self._lock:
            self.sent.append({"method": "editMessageText", "chat_id": chat_id,
                              "message_id": message_id, "text": text})
        logger.info("Telegram simulado: editMessageText chat=%s message_id=%s", chat_id, message_id)

    def answer_callback_query(self, callback_query_id: str, text: str) -> None:
        logger.info("Telegram simulado: answerCallbackQuery")

    def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        return []

    def delete_webhook(self) -> None:
        return None

    def get_me(self) -> dict[str, Any]:
        return {"username": "simulado"}
