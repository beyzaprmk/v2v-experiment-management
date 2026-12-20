"""Atomic file creation.

A file is written to a temporary sibling, flushed and fsynced, then moved into place, so
readers observe either the old content or the complete new content, never a partial write.
"""

import contextlib
import errno
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from v2v_experiment_manager.errors import StorageError


def _fsync_directory(directory: Path) -> None:
    # Persist the rename itself. Not supported on every platform/filesystem; best effort.
    with contextlib.suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_write_bytes(path: Path, data: bytes, *, overwrite: bool = True) -> None:
    """Atomically write ``data`` to ``path``.

    With ``overwrite=False`` the call fails with ``StorageError`` if ``path`` exists; the check
    and the creation are a single atomic ``link`` operation where the filesystem supports it.
    """
    directory = path.parent
    if not directory.is_dir():
        raise StorageError(f"directory does not exist: {directory}")
    fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            os.replace(tmp, path)
        else:
            try:
                os.link(tmp, path)
            except FileExistsError:
                raise StorageError(f"refusing to overwrite existing file: {path}") from None
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV):
                    raise
                # Filesystem without hard links: exclusive create, then content via replace.
                try:
                    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))
                except FileExistsError:
                    raise StorageError(f"refusing to overwrite existing file: {path}") from None
                os.replace(tmp, path)
        _fsync_directory(directory)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()


def atomic_write_text(path: Path, text: str, *, overwrite: bool = True) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), overwrite=overwrite)


def dumps_json(document: Any) -> str:
    """Deterministic, strict JSON (no NaN/Infinity) with a trailing newline."""
    return json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def atomic_write_json(path: Path, document: Any, *, overwrite: bool = True) -> None:
    atomic_write_text(path, dumps_json(document), overwrite=overwrite)
