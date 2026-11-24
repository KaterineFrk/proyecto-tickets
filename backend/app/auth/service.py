"""Lógica de autenticación: login, sesiones y credenciales de integración."""

import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.auth.audit import log_security_event
from app.auth.rate_limit import LoginRateLimiter
from app.config import get_settings
from app.errors import ApiError
from app.models import IntegrationCredential, Organization, User, UserSession
from app.models.base import utc_now
from app.security import (
    DUMMY_PASSWORD_HASH,
    DUMMY_SECRET_HASH,
    generate_session_token,
    hash_password,
    password_needs_rehash,
    sha256_hex,
    verify_password,
)

# Sesiones vencidas o revocadas hace más de esto se borran en el siguiente login del usuario.
SESSION_PURGE_AFTER = timedelta(days=1)


@dataclass(frozen=True)
class AuthenticatedUser:
    session_id: int
    user_id: int
    org_id: int
    org_name: str
    email: str
    full_name: str
    role: str


@dataclass(frozen=True)
class IntegrationPrincipal:
    credential_id: int
    org_id: int
    client_company_id: int
    name: str


@dataclass(frozen=True)
class LoginResult:
    token: str  # se devuelve una sola vez; en la base solo queda su SHA-256
    expires_at: datetime  # con zona UTC
    user: AuthenticatedUser


def invalid_credentials() -> ApiError:
    # Mismo código y mensaje si el correo no existe, el usuario está inactivo o la
    # contraseña es incorrecta (HU-01: no revela si la cuenta existe).
    return ApiError(
        status.HTTP_401_UNAUTHORIZED,
        "credenciales_invalidas",
        "Correo o contraseña incorrectos.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def too_many_attempts(retry_after: int) -> ApiError:
    return ApiError(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "demasiados_intentos",
        "Demasiados intentos fallidos. Espera antes de volver a intentarlo.",
        headers={"Retry-After": str(retry_after)},
    )


def login(
    db: Session, limiter: LoginRateLimiter, email: str, password: str, ip: str
) -> LoginResult:
    # 1) Bloqueo ANTES de Argon2: un atacante bloqueado no consume CPU.
    retry_after = limiter.retry_after(email, ip)
    if retry_after is not None:
        log_security_event(
            "login_bloqueado", email=email, ip=ip, reintentar_en_s=retry_after
        )
        raise too_many_attempts(retry_after)

    # 2) Siempre una verificación Argon2, exista o no el usuario (tiempo parecido).
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        verify_password(DUMMY_PASSWORD_HASH, password)
        reason = "usuario_inexistente"
    elif not verify_password(user.password_hash, password):
        reason = "contrasena_incorrecta"
    elif not user.is_active:
        reason = "usuario_inactivo"
    else:
        reason = None

    if reason is not None or user is None:
        limiter.register_failure(email, ip)
        log_security_event("login_fallido", email=email, ip=ip, motivo=reason)
        raise invalid_credentials()

    # 3) Login correcto.
    limiter.reset(email, ip)
    now = utc_now()
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    _purge_old_sessions(db, user.id, now)

    token = generate_session_token()
    expires_at = now + timedelta(hours=get_settings().session_ttl_hours)
    session = UserSession(
        user_id=user.id, token_hash=sha256_hex(token), created_at=now, expires_at=expires_at
    )
    db.add(session)
    db.flush()
    org_name = db.scalar(select(Organization.name).where(Organization.id == user.org_id))
    authenticated = AuthenticatedUser(
        session_id=session.id,
        user_id=user.id,
        org_id=user.org_id,
        org_name=org_name or "",
        email=user.email,
        full_name=user.full_name,
        role=user.role,
    )
    db.commit()
    log_security_event("login_ok", email=email, ip=ip, user_id=user.id)
    return LoginResult(token=token, expires_at=expires_at.replace(tzinfo=UTC), user=authenticated)


def authenticate_session(db: Session, token: str) -> AuthenticatedUser | None:
    """En cada petición: sesión existente, no vencida, no revocada y usuario activo."""
    row = db.execute(
        select(
            UserSession.id,
            User.id,
            User.org_id,
            Organization.name,
            User.email,
            User.full_name,
            User.role,
        )
        .join(User, User.id == UserSession.user_id)
        .join(Organization, Organization.id == User.org_id)
        .where(
            UserSession.token_hash == sha256_hex(token),
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > utc_now(),
            User.is_active.is_(True),
        )
    ).one_or_none()
    if row is None:
        return None
    return AuthenticatedUser(*row)


def authenticate_credential(db: Session, token: str) -> IntegrationPrincipal | None:
    """Credencial "<prefijo>_<secreto>": busca por prefijo y compara el SHA-256 del secreto
    en tiempo constante. Credencial inexistente o inactiva: None (401)."""
    key_prefix, _, secret = token.partition("_")
    credential = db.scalar(
        select(IntegrationCredential).where(IntegrationCredential.key_prefix == key_prefix)
    )
    expected = credential.secret_hash if credential is not None else DUMMY_SECRET_HASH
    matches = hmac.compare_digest(sha256_hex(secret), expected)
    if credential is None or not matches or not credential.is_active:
        return None
    return IntegrationPrincipal(
        credential_id=credential.id,
        org_id=credential.org_id,
        client_company_id=credential.client_company_id,
        name=credential.name,
    )


def revoke_session(db: Session, session_id: int) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utc_now())
    )
    db.commit()


def revoke_all_sessions(db: Session, user_id: int) -> int:
    """Cierra todas las sesiones vivas de un usuario. Sin endpoint: el reto no incluye
    gestión de usuarios. Desactivar al usuario ya corta sus sesiones en la siguiente petición."""
    result = db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utc_now())
    )
    db.commit()
    return result.rowcount


def _purge_old_sessions(db: Session, user_id: int, now: datetime) -> None:
    """Limpieza sin tareas en segundo plano: al iniciar sesión se borran las sesiones del
    mismo usuario vencidas o revocadas hace más de SESSION_PURGE_AFTER."""
    cutoff = now - SESSION_PURGE_AFTER
    db.execute(
        delete(UserSession).where(
            UserSession.user_id == user_id,
            or_(UserSession.expires_at < cutoff, UserSession.revoked_at < cutoff),
        )
    )
