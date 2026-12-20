import sqlite3
from contextlib import closing

import pytest

from v2v_experiment_manager.archive.backup import backup_database, restore_database, verify_backup
from v2v_experiment_manager.artifacts.hashing import sha256_file
from v2v_experiment_manager.errors import DatabaseError, StorageError


@pytest.fixture
def live_db(tmp_path):
    """A WAL database whose latest commits are still only in the -wal file (no checkpoint)."""
    (tmp_path / "database").mkdir()
    (tmp_path / "backups").mkdir()
    path = tmp_path / "database" / "experiments.sqlite"
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE runs (run_id TEXT PRIMARY KEY)")
    writer.executemany("INSERT INTO runs VALUES (?)", [(f"run-{i}",) for i in range(100)])
    writer.commit()
    yield path, writer
    writer.close()


def count(path):
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return connection.execute("SELECT count(*) FROM runs").fetchone()[0]
    finally:
        connection.close()


def test_backup_includes_uncheckpointed_wal_content(live_db, tmp_path):
    path, _writer = live_db
    wal = path.with_name(path.name + "-wal")
    assert wal.exists() and wal.stat().st_size > 0  # data not yet in the main file

    result = backup_database(path, tmp_path / "backups")
    assert count(result.path) == 100
    assert sha256_file(result.path) == result.sha256
    assert result.checksum_path.read_text() == f"{result.sha256}  {result.path.name}\n"
    with closing(sqlite3.connect(result.path)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # self-contained single file
    assert not result.path.with_name(result.path.name + "-wal").exists()


def test_backups_are_kept_and_never_overwritten(live_db, tmp_path):
    path, _ = live_db
    first = backup_database(path, tmp_path / "backups")
    second = backup_database(path, tmp_path / "backups")
    assert first.path != second.path and first.path.exists() and second.path.exists()
    from datetime import UTC, datetime

    fixed = datetime(2026, 1, 1, tzinfo=UTC)
    backup_database(path, tmp_path / "backups", now=fixed)
    with pytest.raises(StorageError, match="refusing to overwrite"):
        backup_database(path, tmp_path / "backups", now=fixed)
    assert not [p for p in (tmp_path / "backups").iterdir() if p.name.endswith(".partial")]


def test_backup_location_rules(live_db, tmp_path):
    path, _ = live_db
    with pytest.raises(StorageError, match="must not be stored in the database directory"):
        backup_database(path, path.parent)
    with pytest.raises(DatabaseError, match="does not exist"):
        backup_database(tmp_path / "absent.sqlite", tmp_path / "backups")


def test_restore_to_new_path_and_refuse_existing(live_db, tmp_path):
    path, writer = live_db
    backup = backup_database(path, tmp_path / "backups")
    restored = tmp_path / "restored.sqlite"
    restore_database(backup.path, restored)
    assert count(restored) == 100
    with pytest.raises(StorageError, match="restore target exists"):
        restore_database(backup.path, restored)


def test_restore_replace_rolls_live_database_back(live_db, tmp_path):
    path, writer = live_db
    backup = backup_database(path, tmp_path / "backups")
    writer.execute("DELETE FROM runs")
    writer.commit()
    assert count(path) == 0
    restore_database(backup.path, path, replace=True)
    assert count(path) == 100


def test_tampered_backup_is_detected(live_db, tmp_path):
    path, _ = live_db
    backup = backup_database(path, tmp_path / "backups")
    with backup.path.open("r+b") as handle:
        handle.seek(200)
        handle.write(b"\xff" * 16)
    with pytest.raises(DatabaseError, match="does not match its checksum"):
        verify_backup(backup.path)
    with pytest.raises(DatabaseError):
        restore_database(backup.path, tmp_path / "restored.sqlite")
    assert not (tmp_path / "restored.sqlite").exists()
