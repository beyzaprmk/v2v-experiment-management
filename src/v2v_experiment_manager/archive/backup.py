"""Transactionally safe SQLite backup and restore.

The live database runs in WAL mode, so copying the ``.sqlite`` file could miss committed pages
that still live in the ``-wal`` file, or capture a torn state. Backups therefore use SQLite's
online backup API (``sqlite3.Connection.backup``), which produces a consistent snapshot while
other connections keep working. Every backup is:

* written to a temporary file, integrity-checked, converted to a single self-contained file
  (``journal_mode=DELETE``), and only then linked into place without overwriting anything;
* accompanied by a ``.sha256`` sidecar;
* never deleted automatically.
"""

import contextlib
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from v2v_experiment_manager.artifacts.hashing import sha256_file
from v2v_experiment_manager.errors import DatabaseError, StorageError
from v2v_experiment_manager.storage.atomic import atomic_write_text
from v2v_experiment_manager.utils.time import ensure_utc, utc_now


@dataclass(frozen=True)
class BackupResult:
    path: Path
    sha256: str
    checksum_path: Path


def _integrity_check(connection: sqlite3.Connection, label: Path) -> None:
    rows = connection.execute("PRAGMA integrity_check").fetchall()
    if rows != [("ok",)]:
        raise DatabaseError(f"integrity check failed for {label}: {rows[:5]}")


def _close_quietly(*connections: sqlite3.Connection | None) -> None:
    for connection in connections:
        if connection is not None:
            connection.close()


def _copy_database(source: Path, destination: Path) -> None:
    """Online-backup ``source`` into the new file ``destination`` and make it self-contained."""
    src = dst = None
    try:
        src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        dst = sqlite3.connect(destination)
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        _integrity_check(dst, destination)
    except sqlite3.Error as exc:
        raise DatabaseError(f"backup of {source} failed: {exc}") from exc
    finally:
        _close_quietly(src, dst)


def _link_new(tmp: Path, target: Path) -> None:
    try:
        os.link(tmp, target)
    except FileExistsError:
        raise StorageError(f"refusing to overwrite existing file: {target}") from None


def backup_database(database_path: Path, backups_dir: Path, *, now: datetime | None = None) -> BackupResult:
    if not database_path.is_file():
        raise DatabaseError(f"database does not exist: {database_path}")
    if not backups_dir.is_dir():
        raise StorageError(f"backup directory does not exist (run 'storage init'): {backups_dir}")
    if backups_dir.resolve() == database_path.parent.resolve():
        raise StorageError("backups must not be stored in the database directory")
    stamp = ensure_utc(now or utc_now()).strftime("%Y%m%dT%H%M%S%fZ")
    target = backups_dir / f"{database_path.stem}-{stamp}.sqlite"
    tmp = backups_dir / f".{target.name}.partial"
    try:
        _copy_database(database_path, tmp)
        _link_new(tmp, target)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()
    digest = sha256_file(target)
    checksum_path = target.with_name(target.name + ".sha256")
    atomic_write_text(checksum_path, f"{digest}  {target.name}\n", overwrite=False)
    return BackupResult(path=target, sha256=digest, checksum_path=checksum_path)


def verify_backup(backup_path: Path) -> None:
    """Check the sidecar hash (if present) and SQLite integrity of a backup file."""
    if not backup_path.is_file():
        raise DatabaseError(f"backup does not exist: {backup_path}")
    sidecar = backup_path.with_name(backup_path.name + ".sha256")
    if sidecar.is_file():
        expected = sidecar.read_text(encoding="utf-8").split()[0]
        if sha256_file(backup_path) != expected:
            raise DatabaseError(f"backup {backup_path} does not match its checksum file")
    connection = None
    try:
        connection = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True)
        _integrity_check(connection, backup_path)
    except sqlite3.Error as exc:
        raise DatabaseError(f"backup {backup_path} is not a readable SQLite database: {exc}") from exc
    finally:
        _close_quietly(connection)


def restore_database(backup_path: Path, target_path: Path, *, replace: bool = False) -> None:
    """Restore a verified backup to ``target_path``.

    Without ``replace`` the target must not exist. With ``replace`` the content of an existing
    database is replaced through the backup API inside SQLite's own locking, never by copying
    files over a database that may be open.
    """
    verify_backup(backup_path)
    if target_path.exists() and not replace:
        raise StorageError(f"restore target exists (use replace=True to overwrite it): {target_path}")
    if not target_path.parent.is_dir():
        raise StorageError(f"restore target directory does not exist: {target_path.parent}")
    if target_path.exists():
        src = dst = None
        try:
            src = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True)
            dst = sqlite3.connect(target_path)
            src.backup(dst)
            _integrity_check(dst, target_path)
        except sqlite3.Error as exc:
            raise DatabaseError(f"restore into {target_path} failed: {exc}") from exc
        finally:
            _close_quietly(src, dst)
        return
    tmp = target_path.with_name(f".{target_path.name}.partial")
    try:
        _copy_database(backup_path, tmp)
        _link_new(tmp, target_path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()
