"""Cliente de Telegram falso para pruebas: graba las llamadas y simula fallos. Nunca usa la red."""

import itertools
import threading
from collections.abc import Callable
from typing import Any

from app.telegram.client import Button, TelegramError

FAKE_TOKEN = "123456789:AAFakeTokenParaPruebas_noesreal-XYZ"


class FakeTelegramClient:
    def __init__(self, *, simulated: bool = False) -> None:
        self.simulated = simulated
        self.calls: list[dict[str, Any]] = []
        self.updates: list[list[dict[str, Any]]] = []  # lotes que devolverá get_updates
        self.offsets: list[int | None] = []
        # Código que se ejecuta "durante" un sendMessage/editMessageText (antes de responder).
        self.during_send: Callable[[], None] | None = None
        self.send_delay: float = 0.0
        self._failures: dict[str, list[TelegramError]] = {}
        self._delivered_then_timeout: set[str] = set()
        self._ids = itertools.count(1001)
        self._lock = threading.Lock()

    # ------------------------------------------------------------- control de fallos

    def fail_next(self, method: str, error: TelegramError, times: int = 1) -> None:
        self._failures.setdefault(method, []).extend([error] * times)

    def timeout_after_delivery(self, method: str = "sendMessage") -> None:
        """El mensaje SÍ llega al chat, pero la respuesta no vuelve (resultado incierto)."""
        self._delivered_then_timeout.add(method)

    def _maybe_fail(self, method: str) -> None:
        queue = self._failures.get(method)
        if queue:
            raise queue.pop(0)

    def _record(self, method: str, **data: Any) -> None:
        with self._lock:
            self.calls.append({"method": method, **data})

    def sent(self, method: str | None = None) -> list[dict[str, Any]]:
        return [c for c in self.calls if method is None or c["method"] == method]

    # ---------------------------------------------------------------------- interfaz

    def send_message(self, chat_id: int, text: str, buttons: list[Button]) -> int:
        if self.during_send:
            hook, self.during_send = self.during_send, None
            hook()
        if self.send_delay:
            import time
            time.sleep(self.send_delay)
        self._maybe_fail("sendMessage")
        message_id = next(self._ids)
        self._record("sendMessage", chat_id=chat_id, text=text, message_id=message_id,
                     buttons=[b.text for b in buttons])
        if "sendMessage" in self._delivered_then_timeout:
            self._delivered_then_timeout.discard("sendMessage")
            raise TelegramError("timeout", f"timeout en https://api.telegram.org/bot{FAKE_TOKEN}/sendMessage")
        return message_id

    def edit_message_text(self, chat_id: int, message_id: int, text: str,
                          buttons: list[Button]) -> None:
        if self.during_send:
            hook, self.during_send = self.during_send, None
            hook()
        self._maybe_fail("editMessageText")
        self._record("editMessageText", chat_id=chat_id, message_id=message_id, text=text,
                     buttons=[b.text for b in buttons])

    def answer_callback_query(self, callback_query_id: str, text: str) -> None:
        self._maybe_fail("answerCallbackQuery")
        self._record("answerCallbackQuery", callback_query_id=callback_query_id, text=text)

    def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        self.offsets.append(offset)
        return self.updates.pop(0) if self.updates else []

    def delete_webhook(self) -> None:
        self._record("deleteWebhook")

    def get_me(self) -> dict[str, Any]:
        return {"username": "bot_de_prueba"}
