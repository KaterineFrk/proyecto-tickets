"""Solicitudes para integraciones (Authorization: Bearer <prefijo>_<secreto>).

- La empresa cliente la determina la credencial; enviar client_company_id responde 422.
- Solo se ven las solicitudes creadas con la MISMA credencial; el resto responde 404.
- Límite de peticiones por credencial: 429 con Retry-After (caso no regulado por el reto).
"""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.auth.dependencies import RateLimitedIntegration
from app.db import get_db
from app.errors import error_responses
from app.models.ticket import REQUEST_KEY_PATTERN
from app.telegram.dependencies import Scheduler
from app.tickets import service
from app.tickets.pagination import MAX_CURSOR_LENGTH
from app.tickets.schemas import (
    MAX_ID,
    IntegrationTicketCreate,
    IntegrationTicketDetail,
    IntegrationTicketPage,
)

router = APIRouter(prefix="/integracion/tickets", tags=["solicitudes (integración)"])

DbSession = Annotated[Session, Depends(get_db)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=IntegrationTicketDetail,
    summary="Crear solicitud (idempotente)",
    description=(
        "Requiere la cabecera `Idempotency-Key` (1-100 caracteres `A-Z a-z 0-9 . _ : -`; "
        "distingue mayúsculas). Misma clave y mismos datos normalizados (título, "
        "descripción, prioridad, referencia) → **200** con la solicitud existente y "
        "`Idempotent-Replayed: true`, sin crear otra. Misma clave con otros datos → 409. "
        "Sin clave → 422. Otra credencial puede usar la misma clave sin interferir."
    ),
    responses={
        200: {"model": IntegrationTicketDetail, "description": "Repetición: solicitud existente"},
        **error_responses(401, 409, 413, 422, 429, 503),
    },
)
def create_ticket(
    payload: IntegrationTicketCreate,
    response: Response,
    principal: RateLimitedIntegration,
    db: DbSession,
    background: BackgroundTasks,
    schedule_sync: Scheduler,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            pattern=REQUEST_KEY_PATTERN,
            max_length=100,
            description="Identificador de petición elegido por el consumidor.",
        ),
    ],
) -> IntegrationTicketDetail:
    result = service.create_from_integration(db, principal, idempotency_key, payload)
    response.headers["Location"] = f"/integracion/tickets/{result.detail.id}"
    if result.replayed:
        # Repetición: sin otro ticket, evento ni aviso pendiente (alcance.md:77).
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replayed"] = "true"
    else:
        schedule_sync(background, result.detail.id)  # aviso tras el COMMIT
    return result.detail


@router.get(
    "",
    response_model=IntegrationTicketPage,
    summary="Listar mis solicitudes",
    description="Solicitudes creadas con esta credencial, más nuevas primero. Cursor por id.",
    responses=error_responses(401, 422, 429, 503),
)
def list_tickets(
    principal: RateLimitedIntegration,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=50, description="Tamaño de página (1-50).")] = 20,
    cursor: Annotated[str | None, Query(max_length=MAX_CURSOR_LENGTH)] = None,
) -> IntegrationTicketPage:
    return service.list_for_integration(db, principal, limit, cursor)


@router.get(
    "/{ticket_id}",
    response_model=IntegrationTicketDetail,
    summary="Detalle de una solicitud con su historial",
    description="Del panel, de otra credencial o de otra organización: 404.",
    responses=error_responses(401, 404, 422, 429, 503),
)
def get_ticket(
    ticket_id: Annotated[int, Path(gt=0, le=MAX_ID)],
    principal: RateLimitedIntegration,
    db: DbSession,
) -> IntegrationTicketDetail:
    return service.get_integration_detail(db, principal, ticket_id)
