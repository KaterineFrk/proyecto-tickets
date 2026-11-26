"""Esquemas de solicitudes.

Entrada estricta (strict=True, extra="forbid"): 422 ante cualquier dato inválido o campo
extra. Largos del alcance tras recortar espacios extremos: título 1-120, descripción
1-4000, referencia 0-200 (vacía = ausente). Texto plano; se rechaza el carácter NUL.
"""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

Priority = Literal["ALTA", "NORMAL", "BAJA"]
Status = Literal["PENDIENTE", "EN_ATENCION", "RESUELTA"]

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]

MAX_ID = 2**63 - 1


class _TicketInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    title: Title
    description: Description
    priority: Priority
    external_reference: Reference | None = None

    @field_validator("title", "description", "external_reference")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("contiene un carácter no permitido")
        return value

    @field_validator("external_reference")
    @classmethod
    def _empty_reference_is_absent(cls, value: str | None) -> str | None:
        return value or None


def _reject_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("contiene un carácter no permitido")
    return value


class NoteCreate(BaseModel):
    """Nota de avance: 1 a 4000 caracteres tras recortar espacios (alcance.md:28)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    body: Description

    @field_validator("body")
    @classmethod
    def _no_nul(cls, value: str) -> str:
        return _reject_nul(value)


class ResolveRequest(BaseModel):
    """Comentario de resolución obligatorio: 1 a 4000 caracteres (alcance.md:27)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    comment: Description

    @field_validator("comment")
    @classmethod
    def _no_nul(cls, value: str) -> str:
        return _reject_nul(value)


class PanelTicketCreate(_TicketInput):
    """Creación desde el panel (ADMIN): elige la empresa cliente de su organización."""

    client_company_id: Annotated[int, Field(gt=0, le=MAX_ID)]


class IntegrationTicketCreate(_TicketInput):
    """Creación por integración: la empresa la determina la credencial. Enviar
    client_company_id responde 422 (campo extra)."""


# --------------------------------------------------------------------------- salida


class CompanyOut(BaseModel):
    id: int
    name: str


class PersonOut(BaseModel):
    id: int
    full_name: str


class ActorOut(BaseModel):
    kind: Literal["USUARIO", "CREDENCIAL"]
    id: int
    name: str


class OriginOut(BaseModel):
    type: Literal["USUARIO", "INTEGRACION"]
    creator: ActorOut


class TelegramOut(BaseModel):
    status: Literal["PENDIENTE", "ENVIANDO", "SINCRONIZADO", "FALLIDO"]
    synced: bool  # false = el panel indica que falta sincronizar


class TelegramDetailOut(TelegramOut):
    # true si el destino es simulado (is_simulated) o TELEGRAM_MODE=simulado: no hubo envío real.
    simulated: bool = False
    # Solo se completa para ADMIN: los errores de Telegram podrían contener la URL con el
    # token del bot. Para Agentes siempre es null; las integraciones no ven Telegram.
    last_error: str | None = None


class EventOut(BaseModel):
    type: Literal["CREACION", "TOMA", "NOTA", "RESOLUCION"]
    actor: ActorOut
    body: str | None  # texto de la nota; null en los demás tipos
    created_at: AwareDatetime


class TicketListItem(BaseModel):
    id: int
    client_company: CompanyOut
    title: str
    priority: Priority
    status: Status
    assignee: PersonOut | None
    created_at: AwareDatetime
    telegram: TelegramOut


class TicketPage(BaseModel):
    items: list[TicketListItem]
    next_cursor: str | None = Field(description="null cuando no hay más páginas")


class IntegrationTicketListItem(BaseModel):
    id: int
    client_company: CompanyOut
    title: str
    priority: Priority
    status: Status
    assignee: PersonOut | None
    external_reference: str | None
    created_at: AwareDatetime


class IntegrationTicketPage(BaseModel):
    items: list[IntegrationTicketListItem]
    next_cursor: str | None = Field(description="null cuando no hay más páginas")


class TicketDetail(BaseModel):
    id: int
    client_company: CompanyOut
    title: str
    description: str
    priority: Priority
    status: Status
    external_reference: str | None
    origin: OriginOut
    assignee: PersonOut | None
    created_at: AwareDatetime
    taken_at: AwareDatetime | None
    resolved_at: AwareDatetime | None
    resolution_comment: str | None
    history: list[EventOut]


class PanelTicketDetail(TicketDetail):
    telegram: TelegramDetailOut


class IntegrationTicketDetail(TicketDetail):
    """Sin campos de Telegram."""
