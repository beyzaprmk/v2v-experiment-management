"""The backend-neutral execution interface and the shared outcome-to-result mapping."""

from collections.abc import Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any, Protocol, runtime_checkable

from v2v_experiment_manager.domain.models import BackendName, RunResult, RunSpec, RunStatus
from v2v_experiment_manager.runner.process import ProcessOutcome
from v2v_experiment_manager.storage.layout import STDERR_FILE, STDOUT_FILE


@runtime_checkable
class SimulationRunner(Protocol):
    """Executes one ``RunSpec`` and always returns a ``RunResult`` for a started attempt.

    ``RunSpec.argv`` is interpreted in the backend's own filesystem view; use
    :meth:`process_path` to express host paths in that view when rendering the command.
    """

    backend: BackendName

    def check(self) -> None:
        """Raise ``RunnerError`` if the backend cannot execute runs (called before a run)."""

    def describe(self) -> Mapping[str, Any]:
        """Non-secret backend settings recorded in the manifest."""

    def process_path(self, host_path: Path) -> PurePath:
        """``host_path`` as seen by the executed process."""

    def process_environment(
        self, host_environ: Mapping[str, str], allowlist: Sequence[str], fixed: Mapping[str, str]
    ) -> dict[str, str]:
        """The complete environment the executed process receives."""

    def execute(self, spec: RunSpec) -> RunResult: ...


def output_paths(spec: RunSpec) -> tuple[Path, Path]:
    return spec.output_directory / STDOUT_FILE, spec.output_directory / STDERR_FILE


def result_from_outcome(
    spec: RunSpec, backend: BackendName, outcome: ProcessOutcome, *, termination_note: str | None = None
) -> RunResult:
    stdout_path, stderr_path = output_paths(spec)
    if outcome.launch_error is not None:
        status, reason = RunStatus.FAILED, outcome.launch_error
    elif outcome.timed_out:
        status, reason = RunStatus.TIMED_OUT, f"timed out after {spec.timeout_s} s"
    elif outcome.interrupted:
        status, reason = RunStatus.INTERRUPTED, "interrupted by the experiment manager"
    elif outcome.return_code == 0:
        status, reason = RunStatus.COMPLETED, None
    elif outcome.return_code is not None and outcome.return_code < 0:
        status, reason = RunStatus.FAILED, f"terminated by signal {-outcome.return_code}"
    else:
        status, reason = RunStatus.FAILED, f"exit code {outcome.return_code}"
    if termination_note and (outcome.timed_out or outcome.interrupted):
        reason = f"{reason}; {termination_note}"
    return RunResult(
        run_id=spec.run_id,
        backend=backend,
        status=status,
        return_code=outcome.return_code,
        duration_s=outcome.duration_s,
        timed_out=outcome.timed_out,
        started_at=outcome.started_at,
        ended_at=outcome.ended_at,
        stdout_path=stdout_path,
        stderr_path=stderr_path,
        failure_reason=reason,
    )
