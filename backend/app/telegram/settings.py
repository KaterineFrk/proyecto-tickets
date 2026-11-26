"""Validación de la configuración de Telegram al arrancar (alcance.md:119).

"El modo conectado no arranca si falta configuración requerida; un modo simulado debe
identificarse expresamente."
"""

from app.config import Settings

MODE_CONNECTED = "conectado"
MODE_SIMULATED = "simulado"


class TelegramConfigError(RuntimeError):
    """Configuración de Telegram ausente o inválida. El mensaje nunca incluye el token."""


def telegram_mode(settings: Settings) -> str:
    mode = (settings.telegram_mode or "").strip().lower()
    if not mode:
        raise TelegramConfigError(
            "Falta TELEGRAM_MODE. Defínelo en tu .env como 'conectado' (bot real; requiere "
            "TELEGRAM_BOT_TOKEN) o 'simulado' (no se conecta a Telegram)."
        )
    if mode not in (MODE_CONNECTED, MODE_SIMULATED):
        raise TelegramConfigError("TELEGRAM_MODE inválido: usa 'conectado' o 'simulado'.")
    if mode == MODE_CONNECTED and not bot_token(settings):
        raise TelegramConfigError(
            "TELEGRAM_MODE=conectado requiere TELEGRAM_BOT_TOKEN. Agrégalo a tu .env o usa "
            "TELEGRAM_MODE=simulado."
        )
    return mode


def bot_token(settings: Settings) -> str | None:
    if settings.telegram_bot_token is None:
        return None
    token = settings.telegram_bot_token.get_secret_value().strip()
    return token or None
