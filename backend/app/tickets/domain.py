"""Tipos de dominio de las acciones sobre solicitudes, independientes de HTTP.

Los usan las rutas del panel (bloque 4) y el botón Tomar de Telegram (bloque 5): ambos
llaman a las mismas funciones de app/tickets/actions.py y traducen estos resultados y
excepciones a su propio canal (respuesta HTTP o answerCallbackQuery).
"""

from dataclasses import dataclass
from typing import Literal

from app.auth.service import AuthenticatedUser

# Códigos de conflicto (409).
CONFLICT_TAKEN = "ya_tomada"
CONFLICT_RESOLVED = "ya_resuelta"
CONFLICT_NO_NOTES = "no_admite_notas"
CONFLICT_DIFFERENT_RESOLUTION = "resolucion_distinta"
CONFLICT_SYNC_IN_PROGRESS = "sincronizacion_en_curso"


@dataclass(frozen=True)
class Actor:
    """Quién actúa. Desde el panel sale de la sesión; desde Telegram, del vínculo
    tg_user_id → usuario activo de la organización del destino."""

    user_id: int
    org_id: int
    role: str
    full_name: str

    @classmethod
    def from_user(cls, user: AuthenticatedUser) -> "Actor":
        return cls(user_id=user.user_id, org_id=user.org_id, role=user.role, full_name=user.full_name)


@dataclass(frozen=True)
class TakeResult:
    outcome: Literal["TOMADA", "YA_ERA_TUYA"]  # TOMADA: ganó; YA_ERA_TUYA: repetición
    ticket_id: int
    state_version: int  # para la sincronización con Telegram (bloque 5)


@dataclass(frozen=True)
class ResolveResult:
    outcome: Literal["RESUELTA", "YA_RESUELTA_IGUAL"]
    ticket_id: int
    state_version: int


class TicketActionError(Exception):
    """Base de los rechazos de una acción."""


class TicketNotFound(TicketActionError):
    """Inexistente o fuera del ámbito (otra organización o credencial). HTTP 404."""


class ActionForbidden(TicketActionError):
    """En el ámbito, pero sin permiso para la acción (rol o no es el responsable). HTTP 403."""


class TicketConflict(TicketActionError):
    """Estado incompatible. HTTP 409. En una toma perdida incluye al responsable."""

    def __init__(self, code: str, message: str, assignee: tuple[int, str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.assignee = assignee
