"""Usuarios, sesiones y credenciales de integración (docs/modelo-datos.md §2.3-2.5)."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    RESTRICT,
    TABLE_OPTIONS,
    Base,
    DateTime6,
    UBigInt,
    ascii_bin_char,
    ascii_bin_varchar,
    utc_now,
)

ROLE_ADMIN = "ADMIN"
ROLE_AGENT = "AGENTE"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        UniqueConstraint("org_id", "id", name="uq_users_org_id"),
        CheckConstraint("role IN ('ADMIN', 'AGENTE')", name="ck_users_role"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    org_id: Mapped[int] = mapped_column(
        UBigInt, ForeignKey("organizations.id", name="fk_users_org", **RESTRICT)
    )
    # Collation por defecto (sin distinguir mayúsculas); la app lo guarda en minúsculas.
    email: Mapped[str] = mapped_column(String(254))
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(16))
    password_hash: Mapped[str] = mapped_column(String(255))  # Argon2
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)


class UserSession(Base):
    """Sesión web con token opaco; solo se guarda el SHA-256 del token."""

    __tablename__ = "sessions"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_sessions_token_hash"),
        Index("ix_sessions_user", "user_id"),
        CheckConstraint("expires_at > created_at", name="ck_sessions_expiry"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        UBigInt, ForeignKey("users.id", name="fk_sessions_user", **RESTRICT)
    )
    token_hash: Mapped[str] = mapped_column(ascii_bin_char(64))
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime6)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime6)


class IntegrationCredential(Base):
    __tablename__ = "integration_credentials"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "client_company_id"],
            ["client_companies.org_id", "client_companies.id"],
            name="fk_integration_credentials_company",
            **RESTRICT,
        ),
        UniqueConstraint("key_prefix", name="uq_integration_credentials_prefix"),
        UniqueConstraint("secret_hash", name="uq_integration_credentials_secret"),
        UniqueConstraint("org_id", "id", name="uq_integration_credentials_org_id"),
        UniqueConstraint(
            "org_id", "id", "client_company_id", name="uq_integration_credentials_org_id_company"
        ),
        # Índice que MariaDB necesita para la FK (org_id, client_company_id).
        Index("ix_integration_credentials_company", "org_id", "client_company_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    org_id: Mapped[int] = mapped_column(UBigInt)
    client_company_id: Mapped[int] = mapped_column(UBigInt)
    name: Mapped[str] = mapped_column(String(100))
    key_prefix: Mapped[str] = mapped_column(ascii_bin_varchar(16))
    secret_hash: Mapped[str] = mapped_column(ascii_bin_char(64))  # SHA-256 del secreto
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)
