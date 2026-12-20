"""Native execution as a local subprocess."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from v2v_experiment_manager.domain.models import BackendName, RunResult, RunSpec
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.provenance.environment import filter_environment
from v2v_experiment_manager.runner.process import run_process
from v2v_experiment_manager.runner.protocol import output_paths, result_from_outcome


class LocalSubprocessRunner:
    backend = BackendName.LOCAL

    def __init__(self, *, terminate_grace_s: float = 10.0) -> None:
        self.terminate_grace_s = terminate_grace_s

    def check(self) -> None:
        """Nothing to check up front; launch errors are reported in the ``RunResult``."""

    def describe(self) -> Mapping[str, Any]:
        return {"terminate_grace_s": self.terminate_grace_s}

    def process_path(self, host_path: Path) -> Path:
        return host_path

    def process_environment(
        self, host_environ: Mapping[str, str], allowlist: Sequence[str], fixed: Mapping[str, str]
    ) -> dict[str, str]:
        return filter_environment(host_environ, allowlist, fixed)

    def execute(self, spec: RunSpec) -> RunResult:
        if not spec.output_directory.is_dir():
            raise RunnerError(f"output directory does not exist: {spec.output_directory}")
        if not spec.working_directory.is_dir():
            raise RunnerError(f"working directory does not exist: {spec.working_directory}")
        stdout_path, stderr_path = output_paths(spec)
        outcome = run_process(
            spec.argv,
            cwd=spec.working_directory,
            env=spec.environment,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            timeout_s=spec.timeout_s,
            grace_s=self.terminate_grace_s,
        )
        return result_from_outcome(spec, self.backend, outcome)
