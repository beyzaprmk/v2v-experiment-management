"""Native execution as a local subprocess."""

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from v2v_experiment_manager.config.profiles import PreflightCheckResult, ResolvedExecutionPlan
from v2v_experiment_manager.domain.models import BackendName, RunResult, RunSpec
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.provenance.environment import filter_environment
from v2v_experiment_manager.runner.process import run_process
from v2v_experiment_manager.runner.protocol import output_paths, result_from_outcome
from v2v_experiment_manager.runner.shell_session import build_validation_script
from v2v_experiment_manager.storage.layout import STDERR_FILE, STDOUT_FILE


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

    def validate_plan(self, plan: ResolvedExecutionPlan) -> list[PreflightCheckResult]:
        results: list[PreflightCheckResult] = []
        wd = Path(plan.effective_working_directory)
        if not wd.is_dir():
            results.append(
                PreflightCheckResult(
                    name="local.working_directory",
                    passed=False,
                    message=f"working directory does not exist: {wd}",
                )
            )
            return results
        results.append(
            PreflightCheckResult(
                name="local.working_directory",
                passed=True,
                message=f"working directory exists: {wd}",
            )
        )
        for idx, step in enumerate(plan.validation_commands):
            script = build_validation_script(
                environment=plan.environment,
                init_steps=plan.init_steps,
                working_directory=plan.effective_working_directory,
                validation_step=step,
            )
            completed = subprocess.run(
                [plan.shell, "-c", script],
                cwd=wd,
                capture_output=True,
                timeout=30,
                check=False,
            )
            passed = completed.returncode == 0 or step.allow_failure
            detail = (completed.stderr or completed.stdout).decode(errors="replace").strip().splitlines()
            results.append(
                PreflightCheckResult(
                    name=f"validation[{idx}]",
                    passed=passed,
                    message=step.description or f"exit code {completed.returncode}" + (f": {detail[0]}" if detail else ""),
                )
            )
        return results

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

    def execute_plan(self, plan: ResolvedExecutionPlan) -> RunResult:
        """Execute a ``ResolvedExecutionPlan`` in a single controlled shell session."""
        if not plan.host_output_directory.is_dir():
            raise RunnerError(f"output directory does not exist: {plan.host_output_directory}")
        wd = Path(plan.effective_working_directory)
        if not wd.is_dir():
            raise RunnerError(f"working directory does not exist: {wd}")
        stdout_path = plan.host_output_directory / STDOUT_FILE
        stderr_path = plan.host_output_directory / STDERR_FILE
        argv = (plan.shell, "-c", plan.rendered_session_script)
        spec = RunSpec(
            run_id=plan.run_id,
            scenario_id=plan.scenario_id,
            seed=plan.seed,
            parameters=plan.parameters,
            simulation_repository=wd,
            working_directory=wd,
            output_directory=plan.host_output_directory,
            argv=argv,
            environment=plan.environment,
            timeout_s=plan.timeout_s,
        )
        outcome = run_process(
            argv,
            cwd=wd,
            env=plan.environment,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            timeout_s=plan.timeout_s,
            grace_s=plan.terminate_grace_s,
        )
        return result_from_outcome(spec, self.backend, outcome)
