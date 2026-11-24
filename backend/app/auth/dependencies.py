"""Dependencias de autenticación y permisos.

Cada endpoint declara qué principal acepta:
- get_current_user: solo sesiones de usuario (rechaza credenciales de integración).
- get_integration_credential: solo credenciales de integración (rechaza sesiones).
Solo se aceptarán ambas donde el reto lo exija (bloque 3: crear y consultar tickets).

Cuándo 403 y cuándo 404 (orden del reto: 401 → 404 → 403 → 409):
- require_role se usa en acciones que NO apuntan a un recurso concreto
  (p. ej. un Agente que intenta crear un ticket → 403).
- En acciones sobre un recurso, primero se carga filtrando por org_id (o por credencial);
  si no está en el ámbito → 404 siempre, sea cual sea el rol. Después permiso (403)
  y luego estado (409).
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth.audit import log_security_event
from app.auth.service import (
    AuthenticatedUser,
    IntegrationPrincipal,
    authenticate_credential,
    authenticate_session,
)
from app.db import get_db
from app.errors import forbidden, unauthorized
from app.security import CREDENTIAL_TOKEN_RE

MAX_TOKEN_LENGTH = 512

# Dos esquemas sobre la misma cabecera, para que OpenAPI documente ambos por separado.
user_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="SesionUsuario",
    description="Token de sesión devuelto por POST /auth/login.",
)
integration_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="CredencialIntegracion",
    description="Credencial de integración: <prefijo de 12 hex>_<secreto>.",
)


def client_ip(request: Request) -> str:
    # No se confía en X-Forwarded-For: cualquiera puede enviarlo.
    return request.client.host if request.client else "desconocida"


def _bearer_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    if credentials is None or not credentials.credentials:
        raise unauthorized()
    token = credentials.credentials
    if len(token) > MAX_TOKEN_LENGTH:
        raise unauthorized()
    return token


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(user_bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthenticatedUser:
    token = _bearer_token(credentials)
    if CREDENTIAL_TOKEN_RE.match(token):  # credencial de integración: no es una sesión
        raise unauthorized()
    user = authenticate_session(db, token)
    if user is None:
        raise unauthorized()
    return user


def get_integration_credential(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(integration_bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> IntegrationPrincipal:
    token = _bearer_token(credentials)
    if not CREDENTIAL_TOKEN_RE.match(token):  # token de sesión u otro formato
        raise unauthorized()
    principal = authenticate_credential(db, token)
    if principal is None:
        # El prefijo no es secreto: sirve para identificar la credencial en el log.
        log_security_event(
            "credencial_rechazada", ip=client_ip(request), prefijo=token.partition("_")[0]
        )
        raise unauthorized()
    return principal


CurrentUser = Annotated[AuthenticatedUser, Depends(get_current_user)]
CurrentIntegration = Annotated[IntegrationPrincipal, Depends(get_integration_credential)]


def require_role(*roles: str) -> Callable[..., AuthenticatedUser]:
    """Rol incorrecto → 403. Ver la regla 403/404 en el docstring del módulo."""

    def dependency(user: CurrentUser) -> AuthenticatedUser:
        if user.role not in roles:
            raise forbidden()
        return user

    return dependency
