"""ticket_events de solo inserción: triggers que rechazan UPDATE y DELETE.

Consecuencia: las pruebas limpian la base recreando el esquema
(alembic downgrade base + upgrade head), nunca con DELETE.

Revision ID: 0002_ticket_events_inmutable
Revises: 0001_esquema_inicial
Create Date: 2026-11-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_ticket_events_inmutable"
down_revision: str | None = "0001_esquema_inicial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE TRIGGER ticket_events_no_update BEFORE UPDATE ON ticket_events "
        "FOR EACH ROW SIGNAL SQLSTATE '45000' "
        "SET MESSAGE_TEXT = 'ticket_events es de solo inserción'"
    )
    op.execute(
        "CREATE TRIGGER ticket_events_no_delete BEFORE DELETE ON ticket_events "
        "FOR EACH ROW SIGNAL SQLSTATE '45000' "
        "SET MESSAGE_TEXT = 'ticket_events es de solo inserción'"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS ticket_events_no_delete")
    op.execute("DROP TRIGGER IF EXISTS ticket_events_no_update")
