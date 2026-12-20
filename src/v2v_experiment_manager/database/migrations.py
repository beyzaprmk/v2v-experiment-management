"""Programmatic access to the Alembic migrations in the single canonical location ``db/migrations/``.

The migrations are part of the source checkout (next to ``alembic.ini``), not of the installed
package; pass ``alembic_ini`` explicitly when running from elsewhere.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from v2v_experiment_manager.database.connection import create_sqlite_engine, sqlite_url
from v2v_experiment_manager.errors import DatabaseError

_SOURCE_ROOT = Path(__file__).resolve().parents[3]


def default_alembic_ini() -> Path:
    return _SOURCE_ROOT / "alembic.ini"


def alembic_config(database_path: Path, alembic_ini: Path | None = None) -> Config:
    ini = alembic_ini or default_alembic_ini()
    if not ini.is_file():
        raise DatabaseError(f"alembic.ini not found at {ini}; migrations are only available from a source checkout")
    config = Config(str(ini))
    config.set_main_option("sqlalchemy.url", sqlite_url(database_path))
    config.attributes["configure_logger"] = False
    return config


def upgrade(database_path: Path, *, revision: str = "head", alembic_ini: Path | None = None) -> None:
    """Create or migrate the database. Never drops data: migrations are additive and reviewed."""
    if not database_path.parent.is_dir():
        raise DatabaseError(f"database directory does not exist (run 'storage init'): {database_path.parent}")
    command.upgrade(alembic_config(database_path, alembic_ini), revision)


def head_revision(alembic_ini: Path | None = None) -> str | None:
    config = alembic_config(Path("unused.sqlite"), alembic_ini)
    return ScriptDirectory.from_config(config).get_current_head()


def current_revision(database_path: Path) -> str | None:
    if not database_path.is_file():
        return None
    engine = create_sqlite_engine(database_path)
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()


def require_current(database_path: Path, alembic_ini: Path | None = None) -> None:
    """Raise ``DatabaseError`` unless the database exists and is at the head revision."""
    current, head = current_revision(database_path), head_revision(alembic_ini)
    if current != head:
        raise DatabaseError(
            f"database {database_path} is at revision {current or '<none>'}, expected {head}; run 'db upgrade'"
        )
