"""Solicitudes, historial e idempotencia (docs/modelo-datos.md §2.8-2.10)."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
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
    UInt,
    UTinyInt,
    ascii_bin_char,
    ascii_bin_varchar,
    utc_now,
)

PRIORITY_RANK = {"ALTA": 1, "NORMAL": 2, "BAJA": 3}

STATUS_PENDING = "PENDIENTE"
STATUS_IN_PROGRESS = "EN_ATENCION"
STATUS_RESOLVED = "RESUELTA"

ORIGIN_USER = "USUARIO"
ORIGIN_INTEGRATION = "INTEGRACION"

TG_PENDING = "PENDIENTE"
TG_SENDING = "ENVIANDO"
TG_SYNCED = "SINCRONIZADO"
TG_FAILED = "FALLIDO"

EVENT_CREATED = "CREACION"
EVENT_TAKEN = "TOMA"
EVENT_NOTE = "NOTA"
EVENT_RESOLVED = "RESOLUCION"

REQUEST_KEY_PATTERN = r"^[A-Za-z0-9._:-]{1,100}$"


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        # --- Llaves foráneas compuestas: imposible mezclar organizaciones ---
        ForeignKeyConstraint(
            ["org_id", "client_company_id"],
            ["client_companies.org_id", "client_companies.id"],
            name="fk_tickets_company",
            **RESTRICT,
        ),
        ForeignKeyConstraint(
            ["org_id", "assignee_id"],
            ["users.org_id", "users.id"],
            name="fk_tickets_assignee",
            **RESTRICT,
        ),
        ForeignKeyConstraint(
            ["org_id", "created_by_user_id"],
            ["users.org_id", "users.id"],
            name="fk_tickets_creator_user",
            **RESTRICT,
        ),
        ForeignKeyConstraint(
            ["org_id", "created_by_credential_id", "client_company_id"],
            [
                "integration_credentials.org_id",
                "integration_credentials.id",
                "integration_credentials.client_company_id",
            ],
            name="fk_tickets_creator_credential",
            **RESTRICT,
        ),
        UniqueConstraint("org_id", "id", name="uq_tickets_org_id"),
        # --- Índices ---
        Index("ix_tickets_queue", "org_id", "status", "priority_rank", "created_at", "id"),
        # «Mis solicitudes» ordenada como la cola, sin filesort (revisión 0003).
        Index(
            "ix_tickets_assignee",
            "org_id", "assignee_id", "status", "priority_rank", "created_at", "id",
        ),
        Index(
            "ix_tickets_credential", "org_id", "created_by_credential_id", "client_company_id"
        ),
        Index("ix_tickets_company", "org_id", "client_company_id"),
        Index("ix_tickets_creator_user", "org_id", "created_by_user_id"),
        # --- Valores permitidos ---
        CheckConstraint("priority IN ('ALTA', 'NORMAL', 'BAJA')", name="ck_tickets_priority"),
        CheckConstraint(
            "status IN ('PENDIENTE', 'EN_ATENCION', 'RESUELTA')", name="ck_tickets_status"
        ),
        CheckConstraint("origin IN ('USUARIO', 'INTEGRACION')", name="ck_tickets_origin"),
        CheckConstraint(
            "tg_sync_status IN ('PENDIENTE', 'ENVIANDO', 'SINCRONIZADO', 'FALLIDO')",
            name="ck_tickets_tg_sync_status",
        ),
        CheckConstraint(
            "(priority = 'ALTA' AND priority_rank = 1)"
            " OR (priority = 'NORMAL' AND priority_rank = 2)"
            " OR (priority = 'BAJA' AND priority_rank = 3)",
            name="ck_tickets_priority_rank",
        ),
        # --- Longitudes mínimas ---
        CheckConstraint("CHAR_LENGTH(title) >= 1", name="ck_tickets_title_len"),
        CheckConstraint("CHAR_LENGTH(description) >= 1", name="ck_tickets_description_len"),
        CheckConstraint(
            "external_reference IS NULL OR CHAR_LENGTH(external_reference) >= 1",
            name="ck_tickets_external_reference_len",
        ),
        CheckConstraint(
            "resolution_comment IS NULL OR CHAR_LENGTH(resolution_comment) >= 1",
            name="ck_tickets_resolution_comment_len",
        ),
        # --- Coherencia de estado ---
        CheckConstraint(
            "(status = 'PENDIENTE'"
            " AND assignee_id IS NULL AND taken_at IS NULL"
            " AND resolution_comment IS NULL AND resolved_at IS NULL)"
            " OR (status = 'EN_ATENCION'"
            " AND assignee_id IS NOT NULL AND taken_at IS NOT NULL"
            " AND resolution_comment IS NULL AND resolved_at IS NULL)"
            " OR (status = 'RESUELTA'"
            " AND assignee_id IS NOT NULL AND taken_at IS NOT NULL"
            " AND resolution_comment IS NOT NULL AND resolved_at IS NOT NULL)",
            name="ck_tickets_state_coherence",
        ),
        CheckConstraint(
            "taken_at IS NULL OR taken_at >= created_at", name="ck_tickets_taken_after_created"
        ),
        CheckConstraint(
            "resolved_at IS NULL OR resolved_at >= taken_at",
            name="ck_tickets_resolved_after_taken",
        ),
        # --- Origen: exactamente un creador ---
        CheckConstraint(
            "(origin = 'USUARIO'"
            " AND created_by_user_id IS NOT NULL AND created_by_credential_id IS NULL)"
            " OR (origin = 'INTEGRACION'"
            " AND created_by_user_id IS NULL AND created_by_credential_id IS NOT NULL)",
            name="ck_tickets_creator",
        ),
        # --- Telegram ---
        CheckConstraint(
            "(tg_chat_id IS NULL) = (tg_message_id IS NULL)", name="ck_tickets_tg_message"
        ),
        CheckConstraint(
            "(tg_sync_status = 'ENVIANDO'"
            " AND tg_claim_token IS NOT NULL AND tg_claim_expires_at IS NOT NULL)"
            " OR (tg_sync_status <> 'ENVIANDO'"
            " AND tg_claim_token IS NULL AND tg_claim_expires_at IS NULL)",
            name="ck_tickets_tg_claim",
        ),
        CheckConstraint(
            "tg_synced_version IS NULL OR tg_synced_version <= state_version",
            name="ck_tickets_tg_synced_version_max",
        ),
        # IS NOT NULL explícito: con NULL, "x = y" da NULL y el CHECK lo aceptaría.
        CheckConstraint(
            "tg_sync_status <> 'SINCRONIZADO'"
            " OR (tg_synced_version IS NOT NULL AND tg_synced_version = state_version)",
            name="ck_tickets_tg_synced_current",
        ),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    org_id: Mapped[int] = mapped_column(
        UBigInt, ForeignKey("organizations.id", name="fk_tickets_org", **RESTRICT)
    )
    client_company_id: Mapped[int] = mapped_column(UBigInt)
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(4000))
    priority: Mapped[str] = mapped_column(String(8))
    priority_rank: Mapped[int] = mapped_column(UTinyInt)
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING)
    external_reference: Mapped[str | None] = mapped_column(String(200))
    origin: Mapped[str] = mapped_column(String(16))
    created_by_user_id: Mapped[int | None] = mapped_column(UBigInt)
    created_by_credential_id: Mapped[int | None] = mapped_column(UBigInt)
    assignee_id: Mapped[int | None] = mapped_column(UBigInt)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime6)
    resolution_comment: Mapped[str | None] = mapped_column(String(4000))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime6)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, onupdate=utc_now)
    state_version: Mapped[int] = mapped_column(UInt, default=1)
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    tg_sync_status: Mapped[str] = mapped_column(String(16), default=TG_PENDING)
    tg_last_error: Mapped[str | None] = mapped_column(String(500))
    tg_claim_token: Mapped[str | None] = mapped_column(ascii_bin_char(32))
    tg_claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime6)
    tg_synced_version: Mapped[int | None] = mapped_column(UInt)


class TicketEvent(Base):
    """Historial de solo inserción; los triggers de la revisión 0002 impiden UPDATE/DELETE."""

    __tablename__ = "ticket_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "ticket_id"],
            ["tickets.org_id", "tickets.id"],
            name="fk_ticket_events_ticket",
            **RESTRICT,
        ),
        ForeignKeyConstraint(
            ["org_id", "actor_user_id"],
            ["users.org_id", "users.id"],
            name="fk_ticket_events_actor_user",
            **RESTRICT,
        ),
        ForeignKeyConstraint(
            ["org_id", "actor_credential_id"],
            ["integration_credentials.org_id", "integration_credentials.id"],
            name="fk_ticket_events_actor_credential",
            **RESTRICT,
        ),
        # Una sola CREACION, TOMA y RESOLUCION por ticket; las NOTA (once_key NULL) se repiten.
        UniqueConstraint("ticket_id", "once_key", name="uq_ticket_events_once"),
        Index("ix_ticket_events_history", "org_id", "ticket_id", "created_at", "id"),
        # Índices que MariaDB necesita para las FK de actor.
        Index("ix_ticket_events_actor_user", "org_id", "actor_user_id"),
        Index("ix_ticket_events_actor_credential", "org_id", "actor_credential_id"),
        CheckConstraint(
            "event_type IN ('CREACION', 'TOMA', 'NOTA', 'RESOLUCION')",
            name="ck_ticket_events_type",
        ),
        CheckConstraint(
            "(actor_user_id IS NULL) <> (actor_credential_id IS NULL)",
            name="ck_ticket_events_one_actor",
        ),
        CheckConstraint(
            "actor_credential_id IS NULL OR event_type = 'CREACION'",
            name="ck_ticket_events_credential_creates",
        ),
        CheckConstraint(
            "(event_type = 'NOTA') = (body IS NOT NULL)", name="ck_ticket_events_body_note"
        ),
        CheckConstraint(
            "body IS NULL OR CHAR_LENGTH(body) >= 1", name="ck_ticket_events_body_len"
        ),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    org_id: Mapped[int] = mapped_column(UBigInt)
    ticket_id: Mapped[int] = mapped_column(UBigInt)
    event_type: Mapped[str] = mapped_column(String(16))
    actor_user_id: Mapped[int | None] = mapped_column(UBigInt)
    actor_credential_id: Mapped[int | None] = mapped_column(UBigInt)
    body: Mapped[str | None] = mapped_column(String(4000))
    once_key: Mapped[str | None] = mapped_column(
        String(16),
        Computed("CASE WHEN event_type <> 'NOTA' THEN event_type END", persisted=True),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "credential_id"],
            ["integration_credentials.org_id", "integration_credentials.id"],
            name="fk_idempotency_keys_credential",
            **RESTRICT,
        ),
        ForeignKeyConstraint(
            ["org_id", "ticket_id"],
            ["tickets.org_id", "tickets.id"],
            name="fk_idempotency_keys_ticket",
            **RESTRICT,
        ),
        UniqueConstraint("credential_id", "request_key", name="uq_idempotency_keys_request"),
        UniqueConstraint("ticket_id", name="uq_idempotency_keys_ticket"),
        # Índices que MariaDB necesita para las FK compuestas.
        Index("ix_idempotency_keys_credential", "org_id", "credential_id"),
        Index("ix_idempotency_keys_ticket", "org_id", "ticket_id"),
        CheckConstraint(
            f"request_key REGEXP '{REQUEST_KEY_PATTERN}'",
            name="ck_idempotency_keys_request_key",
        ),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(UBigInt, primary_key=True)
    org_id: Mapped[int] = mapped_column(UBigInt)
    credential_id: Mapped[int] = mapped_column(UBigInt)
    request_key: Mapped[str] = mapped_column(ascii_bin_varchar(100))
    payload_hash: Mapped[str] = mapped_column(ascii_bin_char(64))
    ticket_id: Mapped[int] = mapped_column(UBigInt)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now)
