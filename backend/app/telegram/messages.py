"""Texto y botón del aviso (alcance.md:95).

Muestra identificador, empresa cliente, título, prioridad y el botón Tomar. Al cambiar la
solicitud muestra el responsable o Resuelta y retira el botón. NUNCA incluye descripción,
notas ni comentario de resolución. Texto plano (sin parse_mode): nada aportado por usuarios
se interpreta como marcado (alcance.md:30).
"""

import re
from dataclasses import dataclass

from app.models.ticket import STATUS_IN_PROGRESS, STATUS_PENDING
from app.telegram.client import Button

PRIORITY_LABEL = {"ALTA": "Alta", "NORMAL": "Normal", "BAJA": "Baja"}

TAKE_PREFIX = "tomar:"
CALLBACK_DATA_RE = re.compile(r"^tomar:([1-9][0-9]{0,18})$")


@dataclass(frozen=True)
class TicketView:
    """Solo los datos que pueden ir a Telegram."""

    id: int
    company_name: str
    title: str
    priority: str
    status: str
    assignee_name: str | None


def render(ticket: TicketView) -> tuple[str, list[Button]]:
    if ticket.status == STATUS_PENDING:
        status_line = "Estado: Pendiente"
    elif ticket.status == STATUS_IN_PROGRESS:
        status_line = f"Estado: Tomado por {ticket.assignee_name or 'un agente'}"
    else:
        status_line = "Estado: Resuelta"
    text = "\n".join([
        f"Solicitud #{ticket.id} · {ticket.company_name}",
        ticket.title,
        f"Prioridad: {PRIORITY_LABEL.get(ticket.priority, ticket.priority)}",
        status_line,
    ])
    buttons = [Button("Tomar", f"{TAKE_PREFIX}{ticket.id}")] if ticket.status == STATUS_PENDING else []
    return text, buttons


def parse_callback_data(data: str) -> int | None:
    match = CALLBACK_DATA_RE.match(data)
    if match is None:
        return None
    ticket_id = int(match.group(1))
    return ticket_id if ticket_id < 2**63 else None
