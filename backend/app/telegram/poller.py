"""Servicio "telegram": consulta periódica (getUpdates) de los callbacks del botón Tomar.

Corre como servicio aparte de Docker Compose, con una sola réplica: Telegram no admite dos
getUpdates a la vez para el mismo bot. Solo RECIBE callbacks; no reintenta envíos ni recorre
la cola (alcance.md:101 no exige un proceso de trabajos en segundo plano).

Offset: cada update se procesa y DESPUÉS se avanza el offset a update_id + 1; la siguiente
llamada a getUpdates lo confirma ante Telegram. Si el proceso se reinicia, Telegram vuelve
a entregar los no confirmados (hasta 24 h) y se procesan (decisión 6): repetir un callback
ya procesado es inofensivo porque la toma es idempotente.

En TELEGRAM_MODE=simulado no se conecta a la red: espera sin hacer nada y lo anuncia.

Uso: python -m app.telegram.poller
"""

import logging
import signal
import sys
import threading
from typing import Any

from app.config import get_settings
from app.telegram.callbacks import handle_callback
from app.telegram.client import TelegramClient, TelegramError
from app.telegram.clients import TelegramClients, get_telegram_clients
from app.telegram.redact import install_log_redaction, safe_error
from app.telegram.settings import MODE_SIMULATED, TelegramConfigError, bot_token, telegram_mode

logger = logging.getLogger("app.telegram.poller")


def process_update(update: dict[str, Any], client: TelegramClient, clients: TelegramClients) -> None:
    if "callback_query" in update:
        handle_callback(update, reply_client=client, clients=clients)
    # Cualquier otro tipo de update se ignora (además se piden solo callback_query).


def poll_once(
    client: TelegramClient, clients: TelegramClients, offset: int | None, timeout: int
) -> int | None:
    """Una ronda de getUpdates. Devuelve el offset siguiente."""
    for update in client.get_updates(offset, timeout):
        update_id = update.get("update_id")
        if not isinstance(update_id, int):
            continue
        try:
            process_update(update, client, clients)
        except Exception:  # noqa: BLE001 - un update roto no detiene el servicio
            logger.exception("Error procesando un update de Telegram")
        offset = update_id + 1  # avanzar SOLO después de procesar
    return offset


def run(clients: TelegramClients, stop: threading.Event) -> None:
    settings = get_settings()
    if clients.mode == MODE_SIMULATED or clients.real is None:
        logger.warning("TELEGRAM_MODE=simulado: el poller no se conecta a Telegram.")
        stop.wait()
        return

    client = clients.real
    me = client.get_me()
    client.delete_webhook()
    logger.info("Conectado a Telegram como @%s; esperando callbacks.", me.get("username", "?"))
    offset: int | None = None
    while not stop.is_set():
        try:
            offset = poll_once(client, clients, offset, settings.telegram_poll_timeout_seconds)
        except TelegramError as error:
            wait = int(error.retry_after or 5)
            logger.warning("getUpdates falló (%s); reintento en %s s.",
                           safe_error(error.description), wait)
            stop.wait(wait)
        except Exception:  # noqa: BLE001
            logger.exception("Error inesperado en el poller; reintento en 5 s.")
            stop.wait(5)


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    settings = get_settings()
    try:
        telegram_mode(settings)
    except TelegramConfigError as error:
        print(f"Error de configuración: {error}", file=sys.stderr)
        return 2
    install_log_redaction(bot_token(settings))

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    run(get_telegram_clients(), stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
