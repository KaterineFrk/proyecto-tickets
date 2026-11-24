"""Entorno de Alembic: usa el engine y los modelos de la aplicación.

La conexión sale de app/config.py (variables de entorno), nunca de alembic.ini.
"""

from logging.config import fileConfig

from alembic import context

from app.db import engine
from app.models import Base

config = context.config

# Las pruebas pasan configure_logger=False para que Alembic no reconfigure (ni desactive)
# los loggers de la aplicación en cada recreación del esquema.
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Genera el SQL sin conectarse (alembic upgrade head --sql)."""
    context.configure(
        dialect_name="mysql",
        target_metadata=target_metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
