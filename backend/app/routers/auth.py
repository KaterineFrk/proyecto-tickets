"""Endpoints de autenticación. Todas las respuestas de /auth llevan Cache-Control: no-store
(app/middleware.py)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.auth import service
from app.auth.audit import log_security_event
from app.auth.dependencies import CurrentUser, client_ip
from app.auth.rate_limit import LoginRateLimiter, get_login_limiter
from app.auth.schemas import LoginRequest, LoginResponse, OrganizationOut, UserOut
from app.auth.service import AuthenticatedUser
from app.db import get_db
from app.errors import error_responses

router = APIRouter(prefix="/auth", tags=["auth"])


def _user_out(user: AuthenticatedUser) -> UserOut:
    return UserOut(
        id=user.user_id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,  # type: ignore[arg-type]
        organization=OrganizationOut(id=user.org_id, name=user.org_name),
    )


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="Iniciar sesión",
    description=(
        "Devuelve un token de sesión una sola vez; se envía después como "
        "`Authorization: Bearer <token>`. Expira a las `SESSION_TTL_HOURS` horas (8 por defecto). "
        "Correo inexistente, usuario inactivo o contraseña incorrecta responden el mismo 401. "
        "Tras varios fallos responde 429 con `Retry-After` (caso no regulado por el reto)."
    ),
    responses=error_responses(401, 422, 429),
)
def login(
    payload: LoginRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    limiter: Annotated[LoginRateLimiter, Depends(get_login_limiter)],
) -> LoginResponse:
    result = service.login(db, limiter, payload.email, payload.password, client_ip(request))
    return LoginResponse(
        token=result.token, expires_at=result.expires_at, user=_user_out(result.user)
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cerrar sesión",
    description="Revoca la sesión actual. Reutilizar el token después responde 401.",
    responses=error_responses(401),
)
def logout(
    user: CurrentUser, request: Request, db: Annotated[Session, Depends(get_db)]
) -> Response:
    service.revoke_session(db, user.session_id)
    log_security_event("logout", email=user.email, ip=client_ip(request), user_id=user.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me",
    response_model=UserOut,
    summary="Usuario autenticado",
    description="Nombre, rol y organización del usuario de la sesión.",
    responses=error_responses(401),
)
def me(user: CurrentUser) -> UserOut:
    return _user_out(user)
