"""El token del bot nunca llega a logs, errores guardados ni respuestas.

Riesgo concreto: la URL de la Bot API lleva el token (https://api.telegram.org/bot<TOKEN>/...)
y httpx la incluye en sus excepciones y, en nivel INFO, en sus logs.
"""

import logging
import re

# Forma de un token de bot: <id numérico>:<35 caracteres aprox.>, precedido o no de "bot".
_TOKEN_PATTERN = re.compile(r"(bot)?\d{5,}:[A-Za-z0-9_-]{20,}")
REDACTED = "bot<oculto>"
MAX_ERROR_LENGTH = 500

_known_tokens: set[str] = set()


def register_token(token: str | None) -> None:
    """Registra el token real para borrarlo también aunque no tenga la forma habitual."""
    if token:
        _known_tokens.add(token)


def redact(text: str) -> str:
    for token in _known_tokens:
        text = text.replace(token, REDACTED)
    return _TOKEN_PATTERN.sub(REDACTED, text)


def safe_error(text: str) -> str:
    """Texto apto para tg_last_error: sin token y de largo acotado."""
    return redact(text)[:MAX_ERROR_LENGTH]


class RedactTokenFilter(logging.Filter):
    """Filtro para handlers: borra el token de cualquier registro que pase por ellos."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - un formato roto no debe tumbar el log
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def install_log_redaction(token: str | None) -> None:
    """Registra el token, instala el filtro en todos los handlers conocidos y silencia los
    logs de nivel INFO de httpx/httpcore (escriben la URL completa, con el token)."""
    register_token(token)
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    log_filter = RedactTokenFilter()
    loggers = [logging.getLogger(), logging.getLogger("app")]
    loggers += [logging.getLogger(n) for n in ("uvicorn", "uvicorn.error", "uvicorn.access")]
    for logger in loggers:
        for handler in logger.handlers:
            if not any(isinstance(f, RedactTokenFilter) for f in handler.filters):
                handler.addFilter(log_filter)
