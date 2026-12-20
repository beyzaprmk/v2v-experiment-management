"""Alembic environment for the experiment database (SQLite)."""

import os
from logging.config import fileConfig

from alembic import context

from v2v_experiment_manager.database.connection import create_sqlite_engine
from v2v_experiment_manager.database.models import Base

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    url = config.get_main_option("sqlalchemy.url") or os.environ.get("V2V_EM_DATABASE_URL")
    if not url:
        raise RuntimeError("no database URL: use 'v2v-em db upgrade' or set V2V_EM_DATABASE_URL")
    if not url.startswith("sqlite:///"):
        raise RuntimeError(f"only SQLite file URLs are supported, got {url!r}")
    return url


def run_migrations_offline() -> None:
    context.configure(url=_database_url(), target_metadata=target_metadata, render_as_batch=True, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    from pathlib import Path

    engine = create_sqlite_engine(Path(_database_url().removeprefix("sqlite:///")))
    try:
        with engine.connect() as connection:
            # render_as_batch: SQLite ALTER TABLE support for future migrations.
            context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
