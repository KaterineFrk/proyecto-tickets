"""Limitadores en memoria con ventana deslizante.

Dos usos que comparten el mismo almacén (_SlidingWindowStore: candado entre hilos,
limpieza de entradas vencidas y tope de memoria):

1. LoginRateLimiter: intentos fallidos de login.
   - N fallos por (correo, IP) dentro de la ventana bloquean esa combinación durante la
     ventana. Un atacante desde otra IP no puede bloquear a la usuaria legítima.
   - M fallos por IP, con cualquier correo, bloquean esa IP durante la ventana.
   - Los correos inexistentes cuentan igual que los reales: el bloqueo no revela si existen.
   - El bloqueo vence solo; nunca es permanente. Se comprueba ANTES de ejecutar Argon2.

2. RequestRateLimiter: peticiones por credencial de integración (60 por minuto por
   defecto). Al llegar al tope responde 429 con Retry-After hasta que la petición más
   antigua salga de la ventana.

Límites conocidos (documentados): se pierden al reiniciar y no se comparten entre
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

Key = tuple[str, ...]


@dataclass
class _Entry:
    events: deque[float] = field(default_factory=deque)
    blocked_until: float = 0.0


class _SlidingWindowStore:
    """Entradas por clave con marcas de tiempo dentro de una ventana, con tope de memoria."""

    def __init__(
        self, *, window_seconds: float, max_entries: int, clock: Callable[[], float]
    ) -> None:
        self.window_seconds = window_seconds
        self.max_entries = max_entries
        self.clock = clock
        self._entries: OrderedDict[Key, _Entry] = OrderedDict()
        self._lock = threading.Lock()  # los endpoints síncronos corren en varios hilos

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)

    # Los métodos siguientes se llaman con self._lock tomado.

    def _get_or_create(self, key: Key, now: float) -> _Entry:
        entry = self._entries.get(key)
        if entry is None:
            self._make_room(now)
            entry = self._entries[key] = _Entry()
        else:
            self._entries.move_to_end(key)
        self._prune(entry, now)
        return entry

    def _prune(self, entry: _Entry, now: float) -> None:
        while entry.events and entry.events[0] <= now - self.window_seconds:
            entry.events.popleft()

    def _is_expired(self, entry: _Entry, now: float) -> bool:
        self._prune(entry, now)
        return not entry.events and entry.blocked_until <= now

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


class LoginRateLimiter(_SlidingWindowStore):
    def __init__(
        self,
        *,
        max_failures_per_email_ip: int,
        max_failures_per_ip: int,
        window_seconds: float,
        max_entries: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(window_seconds=window_seconds, max_entries=max_entries, clock=clock)
        self.max_failures_per_email_ip = max_failures_per_email_ip
        self.max_failures_per_ip = max_failures_per_ip

    @staticmethod
    def _keys(email: str, ip: str) -> tuple[Key, Key]:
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
                entry = self._get_or_create(key, now)
                entry.events.append(now)
                if len(entry.events) >= limit:
                    entry.blocked_until = now + self.window_seconds
                    entry.events.clear()

    def reset(self, email: str, ip: str) -> None:
        """Login correcto: borra los fallos de esa combinación (no los de la IP)."""
        with self._lock:
            self._entries.pop(self._keys(email, ip)[0], None)


class RequestRateLimiter(_SlidingWindowStore):
    """Como mucho `max_requests` peticiones por clave en cualquier ventana deslizante."""

    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        max_entries: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(window_seconds=window_seconds, max_entries=max_entries, clock=clock)
        self.max_requests = max_requests

    def hit(self, key: str) -> int | None:
        """Registra una petición. Devuelve None si se permite, o los segundos de espera."""
        now = self.clock()
        with self._lock:
            entry = self._get_or_create(("peticiones", key), now)
            if len(entry.events) >= self.max_requests:
                oldest = entry.events[0]
                return max(1, math.ceil(oldest + self.window_seconds - now))
            entry.events.append(now)
            return None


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


@lru_cache
def get_integration_limiter() -> RequestRateLimiter:
    """Instancia única del proceso. Las pruebas la reemplazan con dependency_overrides."""
    settings = get_settings()
    return RequestRateLimiter(
        max_requests=settings.integration_rate_limit_requests,
        window_seconds=settings.integration_rate_limit_window_seconds,
        max_entries=settings.login_limiter_max_entries,
    )
