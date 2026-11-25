"""Acciones sobre solicitudes: tomar, agregar nota y resolver. Sin nada de HTTP.

Las rutas del panel y el botón Tomar de Telegram (bloque 5) llaman a estas mismas
funciones con un Actor. Los rechazos son excepciones de dominio (app/tickets/domain.py);
cada canal las traduce a su respuesta.

Orden de validación del reto (alcance.md:115): ámbito (404) → permiso (403) → estado
(409). Por eso el rol se revisa AQUÍ, después del ámbito, y no con require_role (que
respondería 403 antes de saber si el ticket es de otra organización).

Cada acción es UNA transacción corta (run_write): ámbito sin bloqueo → FOR UPDATE de la
fila del ticket → UPDATE condicional + evento. Un deadlock se reintenta una vez; una
espera de bloqueo vencida (1205) se propaga y responde 503. Si algo falla a mitad, se
deshace todo: nunca queda un ticket tomado o resuelto sin su evento.
"""

from sqlalchemy.orm import Session

from app.auth.service import IntegrationPrincipal
from app.db import run_write
from app.models.auth import ROLE_AGENT
from app.models.base import utc_now
from app.models.ticket import (
    EVENT_NOTE,
    EVENT_RESOLVED,
    EVENT_TAKEN,
    STATUS_IN_PROGRESS,
    STATUS_PENDING,
)
from app.tickets import repository
from app.tickets.domain import (
    CONFLICT_DIFFERENT_RESOLUTION,
    CONFLICT_NO_NOTES,
    CONFLICT_RESOLVED,
    CONFLICT_TAKEN,
    ActionForbidden,
    Actor,
    ResolveResult,
    TakeResult,
    TicketConflict,
    TicketNotFound,
)
from app.tickets.scope import TicketScope, integration_scope


def _check_scope(db: Session, actor: Actor, ticket_id: int) -> None:
    if not repository.ticket_in_scope(db, TicketScope(org_id=actor.org_id), ticket_id):
        raise TicketNotFound()


def take_ticket(db: Session, actor: Actor, ticket_id: int) -> TakeResult:
    """Toma única (alcance.md:59-63; HU-06).

    - Pendiente → En atención con responsable, fecha de toma y UN evento TOMA: TOMADA.
    - Ya es del mismo agente → asignación actual, sin otro evento: YA_ERA_TUYA.
    - De otro agente → TicketConflict(ya_tomada) con el responsable.
    - Resuelta → TicketConflict(ya_resuelta), sin cambios.

    Gana exactamente uno: FOR UPDATE pone en fila a los concurrentes (el segundo lee el
    estado ya cambiado), el UPDATE exige status = PENDIENTE y el UNIQUE
    (ticket_id, once_key) impide un segundo evento TOMA en la base.
    """

    def work() -> TakeResult:
        _check_scope(db, actor, ticket_id)
        if actor.role != ROLE_AGENT:  # alcance.md:44: el Administrador no toma
            raise ActionForbidden()
        row = repository.lock_ticket(db, actor.org_id, ticket_id)
        if row is None:
            raise TicketNotFound()

        if row.status == STATUS_PENDING:
            now = utc_now()
            updated = repository.execute_update(db, repository.take_statement(
                org_id=actor.org_id, ticket_id=ticket_id, assignee_id=actor.user_id, now=now,
            ))
            if updated != 1:  # imposible con la fila bloqueada; por si cambia el diseño
                raise RuntimeError("la toma no actualizó exactamente una fila")
            repository.insert_event(
                db, org_id=actor.org_id, ticket_id=ticket_id, event_type=EVENT_TAKEN,
                actor_user_id=actor.user_id, created_at=now,
            )
            return TakeResult("TOMADA", ticket_id, row.state_version + 1)

        if row.status == STATUS_IN_PROGRESS:
            if row.assignee_id == actor.user_id:
                return TakeResult("YA_ERA_TUYA", ticket_id, row.state_version)
            name = repository.user_full_name(db, actor.org_id, row.assignee_id)
            raise TicketConflict(
                CONFLICT_TAKEN,
                f"La solicitud ya fue tomada por {name}.",
                assignee=(row.assignee_id, name),
            )

        raise TicketConflict(CONFLICT_RESOLVED, "La solicitud ya está resuelta.")

    return run_write(db, work)


def add_note(db: Session, actor: Actor, ticket_id: int, body: str) -> None:
    """Nota de avance (alcance.md:69; HU-07). Solo el responsable, solo En atención.
    No cambia el estado ni state_version; sí updated_at. Dos notas iguales son dos
    entradas (alcance.md:83).

    La fila del ticket se bloquea igual que al resolver: si la resolución confirma
    primero, la nota ve RESUELTA y recibe 409; nunca queda una NOTA después de la
    RESOLUCION en el historial."""
    text = body.strip()

    def work() -> None:
        _check_scope(db, actor, ticket_id)
        row = repository.lock_ticket(db, actor.org_id, ticket_id)
        if row is None:
            raise TicketNotFound()
        # No responsable (incluye Administrador y cualquiera en una Pendiente): 403.
        if actor.role != ROLE_AGENT or row.assignee_id != actor.user_id:
            raise ActionForbidden()
        if row.status != STATUS_IN_PROGRESS:
            raise TicketConflict(CONFLICT_NO_NOTES, "Una solicitud resuelta no admite nuevas notas.")
        now = utc_now()
        repository.insert_event(
            db, org_id=actor.org_id, ticket_id=ticket_id, event_type=EVENT_NOTE,
            actor_user_id=actor.user_id, created_at=now, body=text,
        )
        repository.touch_ticket(db, org_id=actor.org_id, ticket_id=ticket_id, now=now)

    run_write(db, work)


def resolve_ticket(db: Session, actor: Actor, ticket_id: int, comment: str) -> ResolveResult:
    """Resolución (alcance.md:60, 64-65; HU-07). Solo el responsable.

    - En atención → Resuelta con comentario, fecha y evento RESOLUCION: RESUELTA.
    - Ya resuelta con el MISMO comentario (tras recortar espacios) → YA_RESUELTA_IGUAL.
    - Ya resuelta con otro comentario → TicketConflict(resolucion_distinta); se conserva.

    La comparación se hace en Python, no en SQL: la collation de la base no distingue
    mayúsculas y alcance.md:73 no exige normalizarlas ("Listo" ≠ "listo")."""
    text = comment.strip()

    def work() -> ResolveResult:
        _check_scope(db, actor, ticket_id)
        row = repository.lock_ticket(db, actor.org_id, ticket_id)
        if row is None:
            raise TicketNotFound()
        if actor.role != ROLE_AGENT or row.assignee_id != actor.user_id:
            raise ActionForbidden()

        if row.status == STATUS_IN_PROGRESS:
            now = utc_now()
            updated = repository.execute_update(db, repository.resolve_statement(
                org_id=actor.org_id, ticket_id=ticket_id, assignee_id=actor.user_id,
                comment=text, now=now,
            ))
            if updated != 1:
                raise RuntimeError("la resolución no actualizó exactamente una fila")
            repository.insert_event(
                db, org_id=actor.org_id, ticket_id=ticket_id, event_type=EVENT_RESOLVED,
                actor_user_id=actor.user_id, created_at=now,
            )
            return ResolveResult("RESUELTA", ticket_id, row.state_version + 1)

        # Resuelta por este mismo responsable.
        if row.resolution_comment == text:
            return ResolveResult("YA_RESUELTA_IGUAL", ticket_id, row.state_version)
        raise TicketConflict(
            CONFLICT_DIFFERENT_RESOLUTION,
            "La solicitud ya se resolvió con otro comentario; se conserva el original.",
        )

    return run_write(db, work)


def deny_integration_action(db: Session, principal: IntegrationPrincipal, ticket_id: int) -> None:
    """Una integración no toma, anota ni resuelve (alcance.md:44-45). Fuera de su ámbito
    (del panel, de otra credencial u organización) → 404 (alcance.md:48, 111); sobre su
    propia solicitud → 403 (alcance.md:112: conoce la solicitud, sin permiso)."""
    if not repository.ticket_in_scope(db, integration_scope(principal), ticket_id):
        raise TicketNotFound()
    raise ActionForbidden()
