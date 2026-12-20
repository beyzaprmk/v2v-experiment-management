"""Artifact indexing and integrity verification for run directories.

Storage policy: artifact paths are POSIX paths *relative to the run directory*, so a run
directory stays verifiable after it is moved, archived or restored.

The integrity manifest ``artifacts.sha256`` uses the ``sha256sum`` format
(``<hex>  <relative path>``), so it can also be checked with ``sha256sum -c`` from inside the
run directory. ``run_manifest.json`` and ``artifacts.sha256`` themselves are not listed.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, ConfigDict, Field

from artifacts.hashing import sha256_file
from domain.enums import ArtifactRole, ArtifactType
from domain.fields import Identifier, UtcDatetime
from errors import ArtifactIntegrityError
from storage import layout
from storage.atomic import atomic_write_text
from utils.time import utc_now

EXCLUDED_TOP_LEVEL = frozenset({layout.MANIFEST_FILE, layout.INTEGRITY_FILE})


_TOP_LEVEL_TYPES = {
    layout.STDOUT_FILE: ArtifactType.STDOUT,
    layout.STDERR_FILE: ArtifactType.STDERR,
    layout.EVENTS_FILE: ArtifactType.EVENT_LOG,
    layout.MANAGER_EVENTS_FILE: ArtifactType.MANAGER_EVENT_LOG,
}


class ArtifactRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: Identifier
    relative_path: str = Field(min_length=1)
    artifact_type: ArtifactType
    role: ArtifactRole
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    modified_at: UtcDatetime
    indexed_at: UtcDatetime


@dataclass(frozen=True)
class IndexResult:
    records: tuple[ArtifactRecord, ...]
    skipped: tuple[tuple[str, str], ...]  # (relative path, reason)


@dataclass
class IntegrityReport:
    verified: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    mismatched: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.missing or self.mismatched or self.unexpected)

    def summary(self) -> str:
        return (
            f"verified={len(self.verified)} missing={len(self.missing)} "
            f"mismatched={len(self.mismatched)} unexpected={len(self.unexpected)}"
        )


def classify(relative: PurePosixPath) -> tuple[ArtifactType, ArtifactRole]:
    """Classify an artifact into the contract-validated ``ArtifactType`` and ``ArtifactRole``."""
    if relative.parts[0] == layout.ANALYSIS_DIR:
        return ArtifactType.ANALYSIS, ArtifactRole.DERIVED
    if len(relative.parts) == 1 and relative.name in _TOP_LEVEL_TYPES:
        return _TOP_LEVEL_TYPES[relative.name], ArtifactRole.RAW
    if relative.suffix.lower() == ".jsonl":
        return ArtifactType.EVENT_LOG, ArtifactRole.RAW
    return ArtifactType.OTHER, ArtifactRole.RAW


def classify_artifact_format(relative: PurePosixPath | str) -> str:
    """Detailed file-format classification for telemetry, logs, and OMNeT++ outputs.

    Complements ``ArtifactType`` without altering the contract 1.1.0 enum or SQLite CHECK constraints.
    """
    path = PurePosixPath(relative)
    name = path.name.lower()
    suffix = path.suffix.lower()
    if path.parts and path.parts[0] == layout.ANALYSIS_DIR:
        return "analysis_output"
    if len(path.parts) == 1 and name == layout.STDOUT_FILE:
        return "stdout_log"
    if len(path.parts) == 1 and name == layout.STDERR_FILE:
        return "stderr_log"
    if len(path.parts) == 1 and name == layout.MANAGER_EVENTS_FILE:
        return "manager_event_log"
    if len(path.parts) == 1 and name == layout.EXECUTION_PLAN_FILE:
        return "execution_plan"
    if len(path.parts) == 1 and name == layout.EXECUTION_REQUEST_FILE:
        return "execution_request"
    if path.as_posix() == f"{layout.SIMULATION_DIR}/{layout.MANIFEST_FILE}":
        return "simulation_manifest"
    if suffix == ".jsonl":
        return "jsonl_event_log"
    if suffix == ".csv":
        return "csv_telemetry"
    if suffix == ".vec":
        return "omnetpp_vector"
    if suffix == ".sca":
        return "omnetpp_scalar"
    if suffix == ".vci":
        return "omnetpp_vector_index"
    if suffix == ".log":
        return "component_log"
    return "other"


def _candidate_files(run_dir: Path) -> tuple[list[tuple[PurePosixPath, Path]], list[tuple[str, str]]]:
    files: list[tuple[PurePosixPath, Path]] = []
    skipped: list[tuple[str, str]] = []
    for path in sorted(run_dir.rglob("*")):
        relative = PurePosixPath(path.relative_to(run_dir).as_posix())
        if path.is_symlink():
            skipped.append((str(relative), "symbolic link (not followed)"))
        elif not path.is_file():
            continue
        elif len(relative.parts) == 1 and relative.name in EXCLUDED_TOP_LEVEL:
            continue
        elif "\n" in str(relative) or "\\" in str(relative):
            skipped.append((str(relative), "file name contains newline or backslash"))
        else:
            files.append((relative, path))
    return files, skipped


def index_run_directory(run_dir: Path, run_id: str) -> IndexResult:
    """Hash and describe every regular file of a run directory (read-only)."""
    if not run_dir.is_dir():
        raise ArtifactIntegrityError(f"run directory does not exist: {run_dir}")
    files, skipped = _candidate_files(run_dir)
    indexed_at = utc_now()
    records = []
    for relative, path in files:
        stat = path.stat()
        artifact_type, role = classify(relative)
        records.append(
            ArtifactRecord(
                run_id=run_id,
                relative_path=str(relative),
                artifact_type=artifact_type,
                role=role,
                size_bytes=stat.st_size,
                sha256=sha256_file(path),
                modified_at=datetime.fromtimestamp(stat.st_mtime, UTC),
                indexed_at=indexed_at,
            )
        )
    return IndexResult(records=tuple(records), skipped=tuple(skipped))


def render_integrity_manifest(records: tuple[ArtifactRecord, ...] | list[ArtifactRecord]) -> str:
    return "".join(f"{r.sha256}  {r.relative_path}\n" for r in sorted(records, key=lambda r: r.relative_path))


def write_integrity_manifest(run_dir: Path, records: tuple[ArtifactRecord, ...] | list[ArtifactRecord]) -> Path:
    """Write ``artifacts.sha256``; an existing integrity manifest is never replaced."""
    path = run_dir / layout.INTEGRITY_FILE
    atomic_write_text(path, render_integrity_manifest(records), overwrite=False)
    return path


def parse_integrity_manifest(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        raise ArtifactIntegrityError(f"integrity manifest not found: {path}") from None
    entries: dict[str, str] = {}
    for number, line in enumerate(lines, start=1):
        digest, sep, relative = line.partition("  ")
        if not sep or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest) or not relative:
            raise ArtifactIntegrityError(f"{path}:{number}: malformed integrity manifest line")
        if relative in entries:
            raise ArtifactIntegrityError(f"{path}:{number}: duplicate entry {relative!r}")
        entries[relative] = digest
    return entries


def verify_run_directory(run_dir: Path) -> IntegrityReport:
    """Compare the files of ``run_dir`` with its ``artifacts.sha256``."""
    expected = parse_integrity_manifest(run_dir / layout.INTEGRITY_FILE)
    present, _ = _candidate_files(run_dir)
    present_paths = {str(relative): path for relative, path in present}
    report = IntegrityReport()
    for relative, digest in sorted(expected.items()):
        path = present_paths.get(relative)
        if path is None:
            report.missing.append(relative)
        elif sha256_file(path) != digest:
            report.mismatched.append(relative)
        else:
            report.verified.append(relative)
    report.unexpected = sorted(set(present_paths) - set(expected))
    return report
