"""Archiving of complete run directories.

``archives/<scenario_id>/<run_id>.tar.gz`` (+ ``.sha256`` sidecar). A run is archived only if
its integrity manifest verifies; the archive is created without overwriting and the original
run directory is left untouched (deleting it is a separate, explicit decision).
"""

import contextlib
import os
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from v2v_experiment_manager.artifacts.hashing import sha256_file
from v2v_experiment_manager.artifacts.index import IntegrityReport, verify_run_directory
from v2v_experiment_manager.errors import ArtifactIntegrityError, StorageError
from v2v_experiment_manager.storage.atomic import atomic_write_text
from v2v_experiment_manager.utils.ids import validate_identifier


@dataclass(frozen=True)
class ArchiveResult:
    path: Path
    sha256: str


def archive_path(archives_dir: Path, scenario_id: str, run_id: str) -> Path:
    validate_identifier(scenario_id, kind="scenario_id")
    validate_identifier(run_id, kind="run_id")
    return archives_dir / scenario_id / f"{run_id}.tar.gz"


def archive_run(run_dir: Path, archives_dir: Path, *, scenario_id: str, run_id: str) -> ArchiveResult:
    report = verify_run_directory(run_dir)
    if not report.ok:
        raise ArtifactIntegrityError(f"refusing to archive {run_dir}: {report.summary()}")
    target = archive_path(archives_dir, scenario_id, run_id)
    if target.exists():
        raise StorageError(f"archive already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".partial")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with tarfile.open(tmp, "w:gz") as archive:
            archive.add(run_dir, arcname=run_id, recursive=True)
        try:
            os.link(tmp, target)
        except FileExistsError:
            raise StorageError(f"archive already exists: {target}") from None
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()
    digest = sha256_file(target)
    atomic_write_text(target.with_name(target.name + ".sha256"), f"{digest}  {target.name}\n", overwrite=False)
    return ArchiveResult(path=target, sha256=digest)


def verify_archive(path: Path) -> IntegrityReport:
    """Check the archive checksum, then extract to a temporary directory and verify its run integrity."""
    sidecar = path.with_name(path.name + ".sha256")
    if not sidecar.is_file():
        raise ArtifactIntegrityError(f"archive checksum file missing: {sidecar}")
    if sha256_file(path) != sidecar.read_text(encoding="utf-8").split()[0]:
        raise ArtifactIntegrityError(f"archive {path} does not match its checksum")
    with tempfile.TemporaryDirectory() as scratch, tarfile.open(path, "r:gz") as archive:
        archive.extractall(scratch, filter="data")
        roots = [p for p in Path(scratch).iterdir() if p.is_dir()]
        if len(roots) != 1:
            raise ArtifactIntegrityError(f"archive {path} must contain exactly one run directory")
        return verify_run_directory(roots[0])
