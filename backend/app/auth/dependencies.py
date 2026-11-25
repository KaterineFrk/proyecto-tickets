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
from app.auth.rate_limit import RequestRateLimiter, get_integration_limiter
from app.auth.service import (
    AuthenticatedUser,
    IntegrationPrincipal,
    authenticate_credential,
    authenticate_session,
)
from app.db import get_db
from app.errors import forbidden, too_many_requests, unauthorized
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


def _enforce_integration_limit(
    limiter: RequestRateLimiter, principal: IntegrationPrincipal, request: Request
) -> None:
    retry_after = limiter.hit(f"credencial:{principal.credential_id}")
    if retry_after is not None:
        log_security_event(
            "integracion_limitada",
            ip=client_ip(request),
            credential_id=principal.credential_id,
            reintentar_en_s=retry_after,
        )
        raise too_many_requests(
            "demasiadas_peticiones",
            "Demasiadas peticiones con esta credencial. Espera antes de reintentar.",
            retry_after,
        )


def get_rate_limited_integration(
    principal: CurrentIntegration,
    request: Request,
    limiter: Annotated[RequestRateLimiter, Depends(get_integration_limiter)],
) -> IntegrationPrincipal:
    """Credencial válida + límite de peticiones por credencial (429 con Retry-After).
    Orden: 401 (credencial inválida) antes que 429; solo cuentan peticiones autenticadas."""
    _enforce_integration_limit(limiter, principal, request)
    return principal


RateLimitedIntegration = Annotated[IntegrationPrincipal, Depends(get_rate_limited_integration)]


def get_action_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(user_bearer)],
    db: Annotated[Session, Depends(get_db)],
    limiter: Annotated[RequestRateLimiter, Depends(get_integration_limiter)],
) -> AuthenticatedUser | IntegrationPrincipal:
    """Solo para tomar, anotar y resolver: distingue "no autenticado" de "sin permiso".

    - Token ausente, inválido, vencido o de usuario inactivo → 401.
    - Credencial de integración VÁLIDA y activa → se devuelve su principal; la ruta
      responde 404 si la solicitud está fuera de su ámbito y 403 si es suya
      (alcance.md:44-45, 48, 111-112). Cuenta para su límite de peticiones.
    - Sesión válida → el usuario; el rol y el responsable se revisan en el servicio.

    No reemplaza a get_current_user ni a get_integration_credential: es una dependencia
    aparte que reutiliza las mismas funciones de autenticación.
    """
    token = _bearer_token(credentials)
    if CREDENTIAL_TOKEN_RE.match(token):
        principal = authenticate_credential(db, token)
        if principal is None:
            log_security_event(
                "credencial_rechazada", ip=client_ip(request), prefijo=token.partition("_")[0]
            )
            raise unauthorized()
        _enforce_integration_limit(limiter, principal, request)
        return principal
    user = authenticate_session(db, token)
    if user is None:
        raise unauthorized()
    return user


ActionPrincipal = Annotated[
    AuthenticatedUser | IntegrationPrincipal, Depends(get_action_principal)
]


def require_role(*roles: str) -> Callable[..., AuthenticatedUser]:
    """Rol incorrecto → 403. Ver la regla 403/404 en el docstring del módulo."""

    def dependency(user: CurrentUser) -> AuthenticatedUser:
        if user.role not in roles:
            raise forbidden()
        return user

    return dependency
