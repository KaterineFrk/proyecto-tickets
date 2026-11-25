"""Índice de «Mis solicitudes» con el orden de la cola.

Reemplaza ix_tickets_assignee (org_id, assignee_id, status) por
(org_id, assignee_id, status, priority_rank, created_at, id): la lista de En atención
de un agente sale ordenada directamente del índice, sin filesort. Sigue sirviendo a la
FK compuesta fk_tickets_assignee (sus primeras columnas son org_id, assignee_id).

Se hace en un solo ALTER TABLE: MariaDB no permite borrar el índice que usa una FK si
no hay otro que lo reemplace en la misma sentencia.

Revision ID: 0003_indice_mis_solicitudes
Revises: 0002_ticket_events_inmutable
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_indice_mis_solicitudes"
down_revision: str | None = "0002_ticket_events_inmutable"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE tickets "
        "DROP INDEX ix_tickets_assignee, "
        "ADD INDEX ix_tickets_assignee "
        "(org_id, assignee_id, status, priority_rank, created_at, id)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE tickets "
        "DROP INDEX ix_tickets_assignee, "
        "ADD INDEX ix_tickets_assignee (org_id, assignee_id, status)"
    )
