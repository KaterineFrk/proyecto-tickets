"""Migraciones: modelos y esquema coinciden (alembic check) y la 0003 se revierte bien."""

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.db import engine
from tests.conftest import BACKEND_DIR

NEW_ASSIGNEE_INDEX = ["org_id", "assignee_id", "status", "priority_rank", "created_at", "id"]
OLD_ASSIGNEE_INDEX = ["org_id", "assignee_id", "status"]


def _config() -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    config.attributes["configure_logger"] = False
    return config


def _assignee_index_columns() -> list[str]:
    with engine.connect() as conn:
        return list(conn.execute(text(
            "SELECT COLUMN_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'tickets' "
            "AND INDEX_NAME = 'ix_tickets_assignee' ORDER BY SEQ_IN_INDEX"
        )).scalars())


def test_modelos_y_esquema_coinciden_alembic_check():
    command.check(_config())  # lanza excepción si autogenerate detecta diferencias


def test_las_pruebas_corren_con_foreign_key_checks_activas(db, data):
    """El esquema se crea con foreign_key_checks = 0 (conftest), pero las pruebas no:
    una FK compuesta violada debe fallar como en producción."""
    import pytest
    from sqlalchemy.exc import IntegrityError

    assert db.execute(text("SELECT @@SESSION.foreign_key_checks")).scalar() == 1
    with pytest.raises(IntegrityError):  # usuario de otra organización (FK compuesta) → 1452
        db.execute(text(
            "INSERT INTO telegram_links (org_id, user_id, tg_user_id, created_at) "
            "VALUES (:org_b, :user_a, 123, NOW(6))"
        ), {"org_b": data.org_b, "user_a": data.agent.id})
    db.rollback()


def test_las_fk_creadas_son_las_16_esperadas():
    with engine.connect() as conn:
        total = conn.execute(text(
            "SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS "
            "WHERE CONSTRAINT_SCHEMA = DATABASE()"
        )).scalar()
    assert total == 16


def test_0003_reemplaza_el_indice_y_su_downgrade_lo_restaura():
    config = _config()
    assert _assignee_index_columns() == NEW_ASSIGNEE_INDEX

    command.downgrade(config, "0002_ticket_events_inmutable")
    assert _assignee_index_columns() == OLD_ASSIGNEE_INDEX

    command.upgrade(config, "head")
    assert _assignee_index_columns() == NEW_ASSIGNEE_INDEX
    command.check(config)
