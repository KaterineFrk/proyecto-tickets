"""Dependencias de FastAPI para Telegram (las pruebas las reemplazan)."""

from collections.abc import Callable
from typing import Annotated

from fastapi import BackgroundTasks, Depends

from app.telegram.clients import TelegramClients, get_telegram_clients
from app.telegram.sync import sync_in_background

SyncScheduler = Callable[[BackgroundTasks, int], None]


def get_sync_scheduler(
    clients: Annotated[TelegramClients, Depends(get_telegram_clients)],
) -> SyncScheduler:
    """Programa la sincronización para DESPUÉS de responder: la solicitud ya está
    confirmada en la base y la respuesta no espera a Telegram (alcance.md:99)."""

    def schedule(tasks: BackgroundTasks, ticket_id: int) -> None:
        tasks.add_task(sync_in_background, ticket_id, clients)

    return schedule


Clients = Annotated[TelegramClients, Depends(get_telegram_clients)]
Scheduler = Annotated[SyncScheduler, Depends(get_sync_scheduler)]
