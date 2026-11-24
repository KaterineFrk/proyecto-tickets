"""Destinos y vínculos de Telegram (docs/modelo-datos.md §2.6-2.7)."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import RESTRICT, TABLE_OPTIONS, Base, DateTime6, UBigInt, utc_now


class TelegramDestination(Base):
    __tablename__ = "telegram_destinations"
    __table_args__ = (
        UniqueConstraint("org_id", name="uq_telegram_destinations_org"),  # uno por organización
        UniqueConstraint("chat_id", name="uq_telegram_destinations_chat"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    org_id: Mapped[int] = mapped_column(
        UBigInt, ForeignKey("organizations.id", name="fk_telegram_destinations_org", **RESTRICT)
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)  # negativo en grupos
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)


class TelegramLink(Base):
    __tablename__ = "telegram_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "user_id"],
            ["users.org_id", "users.id"],
            name="fk_telegram_links_user",
            **RESTRICT,
        ),
        UniqueConstraint("tg_user_id", name="uq_telegram_links_tg_user"),
        UniqueConstraint("user_id", name="uq_telegram_links_user"),
        # Índice que MariaDB necesita para la FK (org_id, user_id).
        Index("ix_telegram_links_org_user", "org_id", "user_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    org_id: Mapped[int] = mapped_column(UBigInt)
    user_id: Mapped[int] = mapped_column(UBigInt)
    tg_user_id: Mapped[int] = mapped_column(BigInteger)  # from.id de Telegram
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)
