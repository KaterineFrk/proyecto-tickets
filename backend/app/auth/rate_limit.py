"""Límite de intentos fallidos de login, en memoria.

Esquema (umbrales configurables, ver app/config.py):
- N fallos por (correo, IP) dentro de la ventana bloquean esa combinación durante la
  ventana. Un atacante desde otra IP no puede bloquear a la usuaria legítima.
- M fallos por IP, con cualquier correo, bloquean esa IP durante la ventana.
- Los correos inexistentes cuentan igual que los reales: el bloqueo no revela si existen.
- El bloqueo vence solo; nunca es permanente.
- El login comprueba el bloqueo ANTES de ejecutar Argon2.

Límites conocidos (documentados): se pierde al reiniciar y no se comparte entre
procesos; la API corre con un solo proceso de uvicorn.

429 no está en la tabla de códigos del reto: es un caso que el reto no regula.
"""

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

from app.config import get_settings


@dataclass
class _Entry:
    failures: deque[float] = field(default_factory=deque)
    blocked_until: float = 0.0


class LoginRateLimiter:
    def __init__(
        self,
        *,
        max_failures_per_email_ip: int,
        max_failures_per_ip: int,
        window_seconds: float,
        max_entries: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures_per_email_ip = max_failures_per_email_ip
        self.max_failures_per_ip = max_failures_per_ip
        self.window_seconds = window_seconds
        self.max_entries = max_entries
        self.clock = clock
        self._entries: OrderedDict[tuple[str, ...], _Entry] = OrderedDict()
        self._lock = threading.Lock()  # los endpoints síncronos corren en varios hilos

    @staticmethod
    def _keys(email: str, ip: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return ("correo_ip", email, ip), ("ip", ip)

    def retry_after(self, email: str, ip: str) -> int | None:
        """Segundos que faltan para desbloquear, o None si no hay bloqueo."""
        now = self.clock()
        with self._lock:
            waits = [
                entry.blocked_until - now
                for key in self._keys(email, ip)
                if (entry := self._entries.get(key)) is not None and entry.blocked_until > now
            ]
        return max(1, math.ceil(max(waits))) if waits else None

    def register_failure(self, email: str, ip: str) -> None:
        now = self.clock()
        pair_key, ip_key = self._keys(email, ip)
        with self._lock:
            for key, limit in (
                (pair_key, self.max_failures_per_email_ip),
                (ip_key, self.max_failures_per_ip),
            ):
                entry = self._entries.get(key)
                if entry is None:
                    self._make_room(now)
                    entry = self._entries[key] = _Entry()
                else:
                    self._entries.move_to_end(key)
                self._prune(entry, now)
                entry.failures.append(now)
                if len(entry.failures) >= limit:
                    entry.blocked_until = now + self.window_seconds
                    entry.failures.clear()

    def reset(self, email: str, ip: str) -> None:
        """Login correcto: borra los fallos de esa combinación (no los de la IP)."""
        with self._lock:
            self._entries.pop(self._keys(email, ip)[0], None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)

    # ----------------------------------------------------------------- internos

    def _prune(self, entry: _Entry, now: float) -> None:
        while entry.failures and entry.failures[0] <= now - self.window_seconds:
            entry.failures.popleft()

    def _is_expired(self, entry: _Entry, now: float) -> bool:
        self._prune(entry, now)
        return not entry.failures and entry.blocked_until <= now

    def _make_room(self, now: float) -> None:
        """Tope de memoria: limpia entradas vencidas y, si sigue lleno, descarta las
        menos usadas recientemente (preferiblemente sin bloqueo vigente)."""
        if len(self._entries) < self.max_entries:
            return
        for key in [k for k, e in self._entries.items() if self._is_expired(e, now)]:
            del self._entries[key]
        if len(self._entries) < self.max_entries:
            return
        for key in [k for k, e in self._entries.items() if e.blocked_until <= now]:
            del self._entries[key]
            if len(self._entries) < self.max_entries:
                return
        while len(self._entries) >= self.max_entries:
            self._entries.popitem(last=False)


@lru_cache
def get_login_limiter() -> LoginRateLimiter:
    """Instancia única del proceso. Las pruebas la reemplazan con dependency_overrides."""
    settings = get_settings()
    return LoginRateLimiter(
        max_failures_per_email_ip=settings.login_max_failures_per_email_ip,
        max_failures_per_ip=settings.login_max_failures_per_ip,
        window_seconds=settings.login_window_seconds,
        max_entries=settings.login_limiter_max_entries,
    )
