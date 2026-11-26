"""Selección de cliente por destino y dependencia de FastAPI."""

from dataclasses import dataclass, field
from functools import lru_cache

from app.config import get_settings
from app.telegram.client import HttpTelegramClient, SimulatedTelegramClient, TelegramClient
from app.telegram.settings import MODE_SIMULATED, bot_token, telegram_mode


@dataclass
class TelegramClients:
    mode: str
    real: TelegramClient | None  # None en modo simulado
    simulated: TelegramClient = field(default_factory=SimulatedTelegramClient)

    def is_simulated(self, destination_is_simulated: bool) -> bool:
        return self.mode == MODE_SIMULATED or destination_is_simulated or self.real is None

    def for_destination(self, destination_is_simulated: bool) -> TelegramClient:
        """Destino simulado (is_simulated) o modo simulado → nunca la red (alcance.md:93)."""
        if self.is_simulated(destination_is_simulated):
            return self.simulated
        assert self.real is not None
        return self.real


@lru_cache
def get_telegram_clients() -> TelegramClients:
    """Instancia única del proceso. Las pruebas la reemplazan con dependency_overrides."""
    settings = get_settings()
    mode = telegram_mode(settings)
    real = None
    if mode != MODE_SIMULATED:
        real = HttpTelegramClient(
            bot_token(settings) or "",
            connect_timeout=settings.telegram_connect_timeout_seconds,
            read_timeout=settings.telegram_read_timeout_seconds,
        )
    return TelegramClients(mode=mode, real=real)
