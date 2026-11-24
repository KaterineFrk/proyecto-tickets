"""Esquema inicial: las diez tablas de docs/modelo-datos.md.

Orden de creación:
1. Tablas con PK, UNIQUE, CHECK y columna generada.
2. Índices.
3. Llaves foráneas al final. Así cada FK usa los índices declarados aquí y MariaDB
   no crea índices implícitos con otros nombres.

Revision ID: 0001_esquema_inicial
Revises:
Create Date: 2026-11-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0001_esquema_inicial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_uca1400_ai_ci",
}
RESTRICT = {"ondelete": "RESTRICT", "onupdate": "RESTRICT"}

UBIGINT = mysql.BIGINT(unsigned=True)
UINT = mysql.INTEGER(unsigned=True)
UTINYINT = mysql.TINYINT(unsigned=True)
DATETIME6 = mysql.DATETIME(fsp=6)


def ascii_bin_char(length: int) -> mysql.CHAR:
    return mysql.CHAR(length, charset="ascii", collation="ascii_bin")


def ascii_bin_varchar(length: int) -> mysql.VARCHAR:
    return mysql.VARCHAR(length, charset="ascii", collation="ascii_bin")


def pk() -> sa.Column:
    return sa.Column("id", UBIGINT, primary_key=True, autoincrement=True)


def created_at() -> sa.Column:
    return sa.Column("created_at", DATETIME6, nullable=False)


def upgrade() -> None:
    # ------------------------------------------------------------------ tablas
    op.create_table(
        "organizations",
        pk(),
        sa.Column("name", sa.String(100), nullable=False),
        created_at(),
        sa.UniqueConstraint("name", name="uq_organizations_name"),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "client_companies",
        pk(),
        sa.Column("org_id", UBIGINT, nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        created_at(),
        sa.UniqueConstraint("org_id", "id", name="uq_client_companies_org_id"),
        sa.UniqueConstraint("org_id", "name", name="uq_client_companies_org_name"),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "users",
        pk(),
        sa.Column("org_id", UBIGINT, nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        created_at(),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.UniqueConstraint("org_id", "id", name="uq_users_org_id"),
        sa.CheckConstraint("role IN ('ADMIN', 'AGENTE')", name="ck_users_role"),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "sessions",
        pk(),
        sa.Column("user_id", UBIGINT, nullable=False),
        sa.Column("token_hash", ascii_bin_char(64), nullable=False),
        created_at(),
        sa.Column("expires_at", DATETIME6, nullable=False),
        sa.Column("revoked_at", DATETIME6, nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_sessions_token_hash"),
        sa.CheckConstraint("expires_at > created_at", name="ck_sessions_expiry"),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "integration_credentials",
        pk(),
        sa.Column("org_id", UBIGINT, nullable=False),
        sa.Column("client_company_id", UBIGINT, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("key_prefix", ascii_bin_varchar(16), nullable=False),
        sa.Column("secret_hash", ascii_bin_char(64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        created_at(),
        sa.UniqueConstraint("key_prefix", name="uq_integration_credentials_prefix"),
        sa.UniqueConstraint("secret_hash", name="uq_integration_credentials_secret"),
        sa.UniqueConstraint("org_id", "id", name="uq_integration_credentials_org_id"),
        sa.UniqueConstraint(
            "org_id", "id", "client_company_id", name="uq_integration_credentials_org_id_company"
        ),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "telegram_destinations",
        pk(),
        sa.Column("org_id", UBIGINT, nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("is_simulated", sa.Boolean(), nullable=False),
        created_at(),
        sa.UniqueConstraint("org_id", name="uq_telegram_destinations_org"),
        sa.UniqueConstraint("chat_id", name="uq_telegram_destinations_chat"),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "telegram_links",
        pk(),
        sa.Column("org_id", UBIGINT, nullable=False),
        sa.Column("user_id", UBIGINT, nullable=False),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False),
        created_at(),
        sa.UniqueConstraint("tg_user_id", name="uq_telegram_links_tg_user"),
        sa.UniqueConstraint("user_id", name="uq_telegram_links_user"),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "tickets",
        pk(),
        sa.Column("org_id", UBIGINT, nullable=False),
        sa.Column("client_company_id", UBIGINT, nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("description", sa.String(4000), nullable=False),
        sa.Column("priority", sa.String(8), nullable=False),
        sa.Column("priority_rank", UTINYINT, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("external_reference", sa.String(200), nullable=True),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("created_by_user_id", UBIGINT, nullable=True),
        sa.Column("created_by_credential_id", UBIGINT, nullable=True),
        sa.Column("assignee_id", UBIGINT, nullable=True),
        sa.Column("taken_at", DATETIME6, nullable=True),
        sa.Column("resolution_comment", sa.String(4000), nullable=True),
        sa.Column("resolved_at", DATETIME6, nullable=True),
        created_at(),
        sa.Column("updated_at", DATETIME6, nullable=False),
        sa.Column("state_version", UINT, nullable=False),
        sa.Column("tg_chat_id", sa.BigInteger(), nullable=True),
        sa.Column("tg_message_id", sa.BigInteger(), nullable=True),
        sa.Column("tg_sync_status", sa.String(16), nullable=False),
        sa.Column("tg_last_error", sa.String(500), nullable=True),
        sa.Column("tg_claim_token", ascii_bin_char(32), nullable=True),
        sa.Column("tg_claim_expires_at", DATETIME6, nullable=True),
        sa.Column("tg_synced_version", UINT, nullable=True),
        sa.UniqueConstraint("org_id", "id", name="uq_tickets_org_id"),
        # Valores permitidos
        sa.CheckConstraint("priority IN ('ALTA', 'NORMAL', 'BAJA')", name="ck_tickets_priority"),
        sa.CheckConstraint(
            "status IN ('PENDIENTE', 'EN_ATENCION', 'RESUELTA')", name="ck_tickets_status"
        ),
        sa.CheckConstraint("origin IN ('USUARIO', 'INTEGRACION')", name="ck_tickets_origin"),
        sa.CheckConstraint(
            "tg_sync_status IN ('PENDIENTE', 'ENVIANDO', 'SINCRONIZADO', 'FALLIDO')",
            name="ck_tickets_tg_sync_status",
        ),
        sa.CheckConstraint(
            "(priority = 'ALTA' AND priority_rank = 1)"
            " OR (priority = 'NORMAL' AND priority_rank = 2)"
            " OR (priority = 'BAJA' AND priority_rank = 3)",
            name="ck_tickets_priority_rank",
        ),
        # Longitudes mínimas
        sa.CheckConstraint("CHAR_LENGTH(title) >= 1", name="ck_tickets_title_len"),
        sa.CheckConstraint("CHAR_LENGTH(description) >= 1", name="ck_tickets_description_len"),
        sa.CheckConstraint(
            "external_reference IS NULL OR CHAR_LENGTH(external_reference) >= 1",
            name="ck_tickets_external_reference_len",
        ),
        sa.CheckConstraint(
            "resolution_comment IS NULL OR CHAR_LENGTH(resolution_comment) >= 1",
            name="ck_tickets_resolution_comment_len",
        ),
        # Coherencia de estado
        sa.CheckConstraint(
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
        sa.CheckConstraint(
            "taken_at IS NULL OR taken_at >= created_at", name="ck_tickets_taken_after_created"
        ),
        sa.CheckConstraint(
            "resolved_at IS NULL OR resolved_at >= taken_at",
            name="ck_tickets_resolved_after_taken",
        ),
        # Origen: exactamente un creador
        sa.CheckConstraint(
            "(origin = 'USUARIO'"
            " AND created_by_user_id IS NOT NULL AND created_by_credential_id IS NULL)"
            " OR (origin = 'INTEGRACION'"
            " AND created_by_user_id IS NULL AND created_by_credential_id IS NOT NULL)",
            name="ck_tickets_creator",
        ),
        # Telegram
        sa.CheckConstraint(
            "(tg_chat_id IS NULL) = (tg_message_id IS NULL)", name="ck_tickets_tg_message"
        ),
        sa.CheckConstraint(
            "(tg_sync_status = 'ENVIANDO'"
            " AND tg_claim_token IS NOT NULL AND tg_claim_expires_at IS NOT NULL)"
            " OR (tg_sync_status <> 'ENVIANDO'"
            " AND tg_claim_token IS NULL AND tg_claim_expires_at IS NULL)",
            name="ck_tickets_tg_claim",
        ),
        sa.CheckConstraint(
            "tg_synced_version IS NULL OR tg_synced_version <= state_version",
            name="ck_tickets_tg_synced_version_max",
        ),
        sa.CheckConstraint(
            "tg_sync_status <> 'SINCRONIZADO'"
            " OR (tg_synced_version IS NOT NULL AND tg_synced_version = state_version)",
            name="ck_tickets_tg_synced_current",
        ),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "ticket_events",
        pk(),
        sa.Column("org_id", UBIGINT, nullable=False),
        sa.Column("ticket_id", UBIGINT, nullable=False),
        sa.Column("event_type", sa.String(16), nullable=False),
        sa.Column("actor_user_id", UBIGINT, nullable=True),
        sa.Column("actor_credential_id", UBIGINT, nullable=True),
        sa.Column("body", sa.String(4000), nullable=True),
        sa.Column(
            "once_key",
            sa.String(16),
            sa.Computed("CASE WHEN event_type <> 'NOTA' THEN event_type END", persisted=True),
        ),
        created_at(),
        sa.UniqueConstraint("ticket_id", "once_key", name="uq_ticket_events_once"),
        sa.CheckConstraint(
            "event_type IN ('CREACION', 'TOMA', 'NOTA', 'RESOLUCION')",
            name="ck_ticket_events_type",
        ),
        sa.CheckConstraint(
            "(actor_user_id IS NULL) <> (actor_credential_id IS NULL)",
            name="ck_ticket_events_one_actor",
        ),
        sa.CheckConstraint(
            "actor_credential_id IS NULL OR event_type = 'CREACION'",
            name="ck_ticket_events_credential_creates",
        ),
        sa.CheckConstraint(
            "(event_type = 'NOTA') = (body IS NOT NULL)", name="ck_ticket_events_body_note"
        ),
        sa.CheckConstraint(
            "body IS NULL OR CHAR_LENGTH(body) >= 1", name="ck_ticket_events_body_len"
        ),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "idempotency_keys",
        pk(),
        sa.Column("org_id", UBIGINT, nullable=False),
        sa.Column("credential_id", UBIGINT, nullable=False),
        sa.Column("request_key", ascii_bin_varchar(100), nullable=False),
        sa.Column("payload_hash", ascii_bin_char(64), nullable=False),
        sa.Column("ticket_id", UBIGINT, nullable=False),
        created_at(),
        sa.UniqueConstraint("credential_id", "request_key", name="uq_idempotency_keys_request"),
        sa.UniqueConstraint("ticket_id", name="uq_idempotency_keys_ticket"),
        sa.CheckConstraint(
            "request_key REGEXP '^[A-Za-z0-9._:-]{1,100}$'",
            name="ck_idempotency_keys_request_key",
        ),
        **TABLE_OPTIONS,
    )

    # ----------------------------------------------------------------- índices
    op.create_index("ix_sessions_user", "sessions", ["user_id"])
    op.create_index(
        "ix_integration_credentials_company",
        "integration_credentials",
        ["org_id", "client_company_id"],
    )
    op.create_index("ix_telegram_links_org_user", "telegram_links", ["org_id", "user_id"])
    op.create_index(
        "ix_tickets_queue", "tickets", ["org_id", "status", "priority_rank", "created_at", "id"]
    )
    op.create_index("ix_tickets_assignee", "tickets", ["org_id", "assignee_id", "status"])
    op.create_index(
        "ix_tickets_credential",
        "tickets",
        ["org_id", "created_by_credential_id", "client_company_id"],
    )
    op.create_index("ix_tickets_company", "tickets", ["org_id", "client_company_id"])
    op.create_index("ix_tickets_creator_user", "tickets", ["org_id", "created_by_user_id"])
    op.create_index(
        "ix_ticket_events_history", "ticket_events", ["org_id", "ticket_id", "created_at", "id"]
    )
    op.create_index("ix_ticket_events_actor_user", "ticket_events", ["org_id", "actor_user_id"])
    op.create_index(
        "ix_ticket_events_actor_credential", "ticket_events", ["org_id", "actor_credential_id"]
    )
    op.create_index(
        "ix_idempotency_keys_credential", "idempotency_keys", ["org_id", "credential_id"]
    )
    op.create_index("ix_idempotency_keys_ticket", "idempotency_keys", ["org_id", "ticket_id"])

    # ---------------------------------------------------------- llaves foráneas
    fks: list[tuple[str, str, str, list[str], list[str]]] = [
        # (nombre, tabla, tabla referida, columnas, columnas referidas)
        ("fk_client_companies_org", "client_companies", "organizations", ["org_id"], ["id"]),
        ("fk_users_org", "users", "organizations", ["org_id"], ["id"]),
        ("fk_sessions_user", "sessions", "users", ["user_id"], ["id"]),
        (
            "fk_integration_credentials_company",
            "integration_credentials",
            "client_companies",
            ["org_id", "client_company_id"],
            ["org_id", "id"],
        ),
        ("fk_telegram_destinations_org", "telegram_destinations", "organizations", ["org_id"], ["id"]),
        (
            "fk_telegram_links_user",
            "telegram_links",
            "users",
            ["org_id", "user_id"],
            ["org_id", "id"],
        ),
        ("fk_tickets_org", "tickets", "organizations", ["org_id"], ["id"]),
        (
            "fk_tickets_company",
            "tickets",
            "client_companies",
            ["org_id", "client_company_id"],
            ["org_id", "id"],
        ),
        ("fk_tickets_assignee", "tickets", "users", ["org_id", "assignee_id"], ["org_id", "id"]),
        (
            "fk_tickets_creator_user",
            "tickets",
            "users",
            ["org_id", "created_by_user_id"],
            ["org_id", "id"],
        ),
        (
            "fk_tickets_creator_credential",
            "tickets",
            "integration_credentials",
            ["org_id", "created_by_credential_id", "client_company_id"],
            ["org_id", "id", "client_company_id"],
        ),
        (
            "fk_ticket_events_ticket",
            "ticket_events",
            "tickets",
            ["org_id", "ticket_id"],
            ["org_id", "id"],
        ),
        (
            "fk_ticket_events_actor_user",
            "ticket_events",
            "users",
            ["org_id", "actor_user_id"],
            ["org_id", "id"],
        ),
        (
            "fk_ticket_events_actor_credential",
            "ticket_events",
            "integration_credentials",
            ["org_id", "actor_credential_id"],
            ["org_id", "id"],
        ),
        (
            "fk_idempotency_keys_credential",
            "idempotency_keys",
            "integration_credentials",
            ["org_id", "credential_id"],
            ["org_id", "id"],
        ),
        (
            "fk_idempotency_keys_ticket",
            "idempotency_keys",
            "tickets",
            ["org_id", "ticket_id"],
            ["org_id", "id"],
        ),
    ]
    for name, source, referent, local_cols, remote_cols in fks:
        op.create_foreign_key(name, source, referent, local_cols, remote_cols, **RESTRICT)


def downgrade() -> None:
    # Orden inverso de dependencias; al borrar cada tabla caen sus FK e índices.
    for table in (
        "idempotency_keys",
        "ticket_events",
        "tickets",
        "telegram_links",
        "telegram_destinations",
        "integration_credentials",
        "sessions",
        "users",
        "client_companies",
        "organizations",
    ):
        op.drop_table(table)
