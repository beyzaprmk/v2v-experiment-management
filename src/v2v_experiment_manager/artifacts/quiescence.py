"""Quiescence of a run directory: no file is still being written when the hashes are taken.

Integrity is ``verified`` only if all of these hold, in this order:

1. the run has a terminal result;
2. process cleanup is ``verified`` (no process of the run is left, see ``runner.process``);
3. two consecutive snapshots of the run directory, ``quiet_period_s`` apart, are identical
   (same files, sizes and modification times);
4. the snapshot taken after hashing equals the one taken before hashing.

Otherwise the hashes are still recorded (they describe what was observed), but integrity is
``unverified`` and the reasons are stored with the run.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from v2v_experiment_manager.domain.enums import CleanupStatus, IntegrityStatus
from v2v_experiment_manager.domain.models import ProcessCleanup

Snapshot = dict[str, tuple[int, int]]  # relative path -> (size, mtime_ns)


def snapshot(run_dir: Path, exclude: frozenset[str] = frozenset()) -> Snapshot:
    """Size and modification time of every regular file (symbolic links are not followed)."""
    result: Snapshot = {}
    for path in run_dir.rglob("*"):
        relative = path.relative_to(run_dir).as_posix()
        if relative in exclude or path.is_symlink() or not path.is_file():
            continue
        try:
            stat = path.stat()
        except FileNotFoundError:  # removed while scanning: the directory is not quiescent
            result[relative] = (-1, -1)
            continue
        result[relative] = (stat.st_size, stat.st_mtime_ns)
    return result


@dataclass
class QuiescenceResult:
    quiescent: bool
    waited_s: float
    detail: str | None = None
    final: Snapshot = field(default_factory=dict)


def wait_for_quiescence(
    run_dir: Path, *, quiet_period_s: float, timeout_s: float, exclude: frozenset[str] = frozenset()
) -> QuiescenceResult:
    """Wait until the directory is unchanged for ``quiet_period_s`` (at most ``timeout_s``)."""
    start = time.monotonic()
    previous = snapshot(run_dir, exclude)
    while True:
        time.sleep(quiet_period_s)
        current = snapshot(run_dir, exclude)
        if current == previous:
            return QuiescenceResult(True, time.monotonic() - start, final=current)
        if time.monotonic() - start >= timeout_s:
            changed = sorted(set(current.items()) ^ set(previous.items()))
            names = sorted({name for name, _ in changed})[:10]
            return QuiescenceResult(False, time.monotonic() - start,
                                    f"run directory still changing after {timeout_s} s: {', '.join(names)}", current)
        previous = current


class IntegrityAssessment(BaseModel):
    """Stored in the manifest (``integrity``) and the database (``runs.integrity_status``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: IntegrityStatus
    cleanup_status: CleanupStatus | None
    quiescent: bool | None
    quiet_period_s: float
    reasons: tuple[str, ...] = ()


def assess_integrity(
    cleanup: ProcessCleanup | None, quiescence: QuiescenceResult | None, *, changed_during_hashing: bool,
    quiet_period_s: float,
) -> IntegrityAssessment:
    reasons = []
    if cleanup is None:
        reasons.append("process cleanup was not performed or not recorded")
    elif cleanup.status is not CleanupStatus.VERIFIED:
        reasons.append(f"process cleanup {cleanup.status.value}: {'; '.join(cleanup.survivors or cleanup.notes) or 'no detail'}")
    if quiescence is None:
        reasons.append("quiescence was not checked")
    elif not quiescence.quiescent:
        reasons.append(quiescence.detail or "run directory not quiescent")
    if changed_during_hashing:
        reasons.append("files changed while they were being hashed")
    return IntegrityAssessment(
        status=IntegrityStatus.UNVERIFIED if reasons else IntegrityStatus.VERIFIED,
        cleanup_status=cleanup.status if cleanup else None,
        quiescent=quiescence.quiescent if quiescence else None,
        quiet_period_s=quiet_period_s,
        reasons=tuple(reasons),
    )
