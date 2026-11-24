"""Organizaciones de soporte y empresas cliente (docs/modelo-datos.md §2.1-2.2)."""

from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import RESTRICT, TABLE_OPTIONS, Base, DateTime6, UBigInt, utc_now


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        UniqueConstraint("name", name="uq_organizations_name"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)


class ClientCompany(Base):
    __tablename__ = "client_companies"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="uq_client_companies_org_id"),
        UniqueConstraint("org_id", "name", name="uq_client_companies_org_name"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    org_id: Mapped[int] = mapped_column(
        UBigInt, ForeignKey("organizations.id", name="fk_client_companies_org", **RESTRICT)
    )
    name: Mapped[str] = mapped_column(String(150))
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)
