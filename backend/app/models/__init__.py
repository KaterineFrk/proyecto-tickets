"""Modelo de datos. Importar este paquete registra todas las tablas en Base.metadata."""

from app.models.auth import IntegrationCredential, User, UserSession
from app.models.base import Base
from app.models.org import ClientCompany, Organization
from app.models.telegram import TelegramDestination, TelegramLink
from app.models.ticket import IdempotencyKey, Ticket, TicketEvent

__all__ = [
    "Base",
    "ClientCompany",
    "IdempotencyKey",
    "IntegrationCredential",
    "Organization",
    "TelegramDestination",
    "TelegramLink",
    "Ticket",
    "TicketEvent",
    "User",
    "UserSession",
]
