"""Execution inside an existing, already running container via ``docker exec``.

This backend never creates, starts, stops or reconfigures containers, and it does not assume a
container name or any container path: everything comes from ``execution.docker``.

``docker exec`` cannot add volume mounts. Outputs therefore reach the host only through mounts
the container already has; ``path_mappings`` must describe them, and :meth:`check` compares
them with ``docker inspect`` before each run.

Run-scoped termination inside the container. Terminating the local ``docker exec`` client
does not terminate the process started in the container. Every run is therefore started with
the environment variable ``V2V_EM_RUN_ID=<run_id>``, which all its descendants inherit. After
the client has exited (normally, on failure, on timeout or on interrupt), a second
``docker exec`` lists the container's processes whose ``/proc/<pid>/environ`` contains exactly
that entry, sends SIGTERM, then SIGKILL after the grace period, and reports any survivor. Only
processes carrying this run's marker are signalled: the container is never stopped and
unrelated processes are not touched. A process that clears its own environment loses the
marker and cannot be found (documented limitation).
"""

import json
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from dataclasses import replace

from v2v_experiment_manager.config.models import DockerConfig
from v2v_experiment_manager.config.profiles import PreflightCheckResult, ResolvedExecutionPlan
from v2v_experiment_manager.domain.enums import CleanupStatus
from v2v_experiment_manager.domain.models import BackendName, ProcessCleanup, RunResult, RunSpec
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.runner.process import run_process
from v2v_experiment_manager.runner.protocol import output_paths, result_from_outcome
from v2v_experiment_manager.runner.shell_session import build_validation_script
from v2v_experiment_manager.storage.layout import STDERR_FILE, STDOUT_FILE

# Variables the docker *client* needs on the host. They are not forwarded into the container.
CLIENT_ENVIRONMENT = ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY")

RUN_MARKER_VARIABLE = "V2V_EM_RUN_ID"

# Executed with ``sh -c`` inside the container: $1 = marker entry, $2 = grace seconds.
# Prints "found <pids>", then "survivors <pids>" (empty when none). Exit 0 = nothing left.
CONTAINER_CLEANUP_SCRIPT = r"""
marker="$1"; grace="$2"
find_run() {
  for d in /proc/[0-9]*; do
    p="${d#/proc/}"
    tr '\0' '\n' < "$d/environ" 2>/dev/null | grep -qxF "$marker" && printf '%s ' "$p"
  done
}
wait_gone() {
  n=0
  while [ "$n" -lt "$1" ]; do
    [ -z "$(find_run)" ] && return 0
    sleep 0.1; n=$((n + 1))
  done
  return 1
}
pids="$(find_run)"
echo "found $pids"
if [ -n "$pids" ]; then
  kill -TERM $pids 2>/dev/null
  if ! wait_gone "$((grace * 10))"; then
    left="$(find_run)"; echo "sigkill $left"
    [ -n "$left" ] && kill -KILL $left 2>/dev/null
    wait_gone 50
  fi
fi
left="$(find_run)"
echo "survivors $left"
[ -z "$left" ]
"""

CommandRunner = Callable[..., subprocess.CompletedProcess[bytes]]


class DockerCliAdapter:
    """Adapter isolating Docker CLI invocation and command construction from orchestration."""

    def __init__(
        self,
        executable: str,
        container: str,
        *,
        exec_user: str | None = None,
        client_env: Mapping[str, str],
        command_runner: CommandRunner = subprocess.run,
    ) -> None:
        self.executable = executable
        self.container = container
        self.exec_user = exec_user
        self.client_env = dict(client_env)
        self.command_runner = command_runner

    def inspect(self) -> dict[str, Any]:
        argv = [self.executable, "inspect", "--type", "container", self.container]
        try:
            completed = self.command_runner(argv, capture_output=True, env=self.client_env, timeout=30, check=False)
        except FileNotFoundError:
            raise RunnerError(f"docker executable {self.executable!r} not found") from None
        except subprocess.TimeoutExpired:
            raise RunnerError("docker inspect timed out") from None
        if completed.returncode != 0:
            message = completed.stderr.decode(errors="replace").strip()
            raise RunnerError(f"docker inspect {self.container!r} failed: {message}")
        try:
            data = json.loads(completed.stdout)
            return data[0]
        except (ValueError, LookupError, TypeError) as exc:
            raise RunnerError(f"unexpected docker inspect output: {exc}") from exc

    def build_exec_argv(
        self,
        *,
        workdir: str,
        environment: Mapping[str, str],
        run_id: str | None,
        command: Sequence[str],
    ) -> list[str]:
        argv = [self.executable, "exec", "--workdir", workdir]
        if self.exec_user:
            argv += ["--user", self.exec_user]
        for name, value in sorted(environment.items()):
            argv += ["--env", f"{name}={value}"]
        if run_id is not None:
            argv += ["--env", f"{RUN_MARKER_VARIABLE}={run_id}"]
        return [*argv, self.container, *command]

    def run_exec(
        self,
        *,
        workdir: str,
        environment: Mapping[str, str],
        command: Sequence[str],
        timeout_s: float = 30.0,
    ) -> subprocess.CompletedProcess[bytes]:
        argv = self.build_exec_argv(workdir=workdir, environment=environment, run_id=None, command=command)
        return self.command_runner(argv, capture_output=True, env=self.client_env, timeout=timeout_s, check=False)


class DockerExecRunner:
    backend = BackendName.DOCKER

    def __init__(
        self,
        config: DockerConfig,
        *,
        terminate_grace_s: float = 10.0,
        host_environ: Mapping[str, str] | None = None,
        command_runner: CommandRunner = subprocess.run,
    ) -> None:
        self.config = config
        self.terminate_grace_s = terminate_grace_s
        environ = os.environ if host_environ is None else host_environ
        self._client_env = {name: environ[name] for name in CLIENT_ENVIRONMENT if name in environ}
        self._command_runner = command_runner
        self.adapter = DockerCliAdapter(
            config.executable,
            config.container,
            exec_user=config.exec_user,
            client_env=self._client_env,
            command_runner=command_runner,
        )
        self._last_image: str | None = None

    # -- configuration -----------------------------------------------------------------------

    def describe(self) -> Mapping[str, Any]:
        info: dict[str, Any] = {
            "executable": self.config.executable,
            "container": self.config.container,
            "exec_user": self.config.exec_user,
            "path_mappings": [{"host": str(m.host), "container": str(m.container)} for m in self.config.path_mappings],
            "terminate_grace_s": self.terminate_grace_s,
        }
        if self._last_image is not None:
            info["image"] = self._last_image
        return info

    def process_path(self, host_path: Path) -> PurePosixPath:
        """Translate a host path through the longest matching ``path_mappings`` entry."""
        host_path = Path(host_path)
        best = None
        for mapping in self.config.path_mappings:
            try:
                relative = host_path.relative_to(mapping.host)
            except ValueError:
                continue
            if best is None or len(mapping.host.parts) > len(best[0].host.parts):
                best = (mapping, relative)
        if best is None:
            raise RunnerError(f"host path {host_path} is not covered by execution.docker.path_mappings")
        mapping, relative = best
        return mapping.container.joinpath(*relative.parts)

    def process_environment(
        self, host_environ: Mapping[str, str], allowlist: Sequence[str], fixed: Mapping[str, str]
    ) -> dict[str, str]:
        """Only the configured fixed values: host variables (PATH, ...) are meaningless in the container."""
        return dict(fixed)

    # -- preflight ---------------------------------------------------------------------------

    def _inspect(self) -> dict[str, Any]:
        info = self.adapter.inspect()
        image = info.get("Config", {}).get("Image") or info.get("Image")
        if isinstance(image, str) and image:
            self._last_image = image
        return info

    def inspect_container(self) -> dict[str, Any]:
        """Inspect container state, image, and mounts through the Docker CLI adapter."""
        return self._inspect()

    def check(self) -> None:
        """Verify that the container is running and that every path mapping is an existing mount."""
        info = self._inspect()
        if not info.get("State", {}).get("Running"):
            raise RunnerError(f"container {self.config.container!r} is not running (it is not started by this tool)")
        mounts = [(PurePosixPath(m["Destination"]), Path(m["Source"])) for m in info.get("Mounts", []) if "Destination" in m and "Source" in m]
        for mapping in self.config.path_mappings:
            if not any(self._mount_covers(mapping.host, mapping.container, dest, src) for dest, src in mounts):
                raise RunnerError(
                    f"container {self.config.container!r} has no mount exposing host path {mapping.host} at "
                    f"{mapping.container}; mounts cannot be added with docker exec and must be configured "
                    "when the container is created"
                )

    def validate_plan(self, plan: ResolvedExecutionPlan) -> list[PreflightCheckResult]:
        """Verify container readiness, mounts, and plan validation commands inside the container."""
        results: list[PreflightCheckResult] = []
        try:
            self.check()
            results.append(
                PreflightCheckResult(
                    name="docker.container",
                    passed=True,
                    message=f"container {self.config.container!r} is running and mounts verified"
                    + (f" (image={self._last_image})" if self._last_image else ""),
                )
            )
        except RunnerError as exc:
            results.append(PreflightCheckResult(name="docker.container", passed=False, message=str(exc)))
            return results

        workdir = plan.container_working_directory or plan.effective_working_directory
        for idx, step in enumerate(plan.validation_commands):
            script = build_validation_script(
                environment=plan.environment,
                init_steps=plan.init_steps,
                working_directory=plan.effective_working_directory,
                validation_step=step,
            )
            completed = self.adapter.run_exec(
                workdir=workdir,
                environment=plan.environment,
                command=[plan.shell, "-c", script],
                timeout_s=30.0,
            )
            passed = completed.returncode == 0 or step.allow_failure
            detail = (completed.stderr or completed.stdout).decode(errors="replace").strip().splitlines()
            msg = step.description or f"validation command {idx}"
            if not passed:
                msg += f" failed (exit {completed.returncode})" + (f": {detail[0]}" if detail else "")
            elif detail:
                msg += f" ok ({detail[0]})"
            results.append(PreflightCheckResult(name=f"validation[{idx}]", passed=passed, message=msg))
        return results

    @staticmethod
    def _mount_covers(host: Path, container: PurePosixPath, destination: PurePosixPath, source: Path) -> bool:
        try:
            relative = container.relative_to(destination)
        except ValueError:
            return False
        return source.joinpath(*relative.parts).resolve() == host.resolve()

    # -- execution ---------------------------------------------------------------------------

    def build_argv(self, spec: RunSpec) -> list[str]:
        return self.adapter.build_exec_argv(
            workdir=str(self.process_path(spec.working_directory)),
            environment=spec.environment,
            run_id=spec.run_id,
            command=spec.argv,
        )

    def build_plan_argv(self, plan: ResolvedExecutionPlan) -> list[str]:
        """Build the ``docker exec`` argv that runs the plan in ONE controlled shell session."""
        workdir = plan.container_working_directory or plan.effective_working_directory
        return self.adapter.build_exec_argv(
            workdir=workdir,
            environment=plan.environment,
            run_id=plan.run_id,
            command=[plan.shell, "-c", plan.rendered_session_script],
        )

    def terminate_run_in_container(self, run_id: str) -> ProcessCleanup:
        """Terminate every container process carrying this run's marker and verify none is left."""
        grace = max(1, int(round(self.terminate_grace_s)))
        argv = [self.config.executable, "exec"]
        if self.config.exec_user:
            argv += ["--user", self.config.exec_user]
        argv += [self.config.container, "sh", "-c", CONTAINER_CLEANUP_SCRIPT, "cleanup",
                 f"{RUN_MARKER_VARIABLE}={run_id}", str(grace)]
        scope = f"container {self.config.container!r}: processes with {RUN_MARKER_VARIABLE}={run_id}"
        try:
            completed = self._command_runner(argv, capture_output=True, env=self._client_env, timeout=grace + 60, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return ProcessCleanup(status=CleanupStatus.UNVERIFIED, scope=scope, notes=(f"container cleanup could not run: {exc}",))
        lines = {line.split(" ", 1)[0]: line.partition(" ")[2].split() for line in completed.stdout.decode(errors="replace").splitlines() if line}
        if "found" not in lines or "survivors" not in lines:
            detail = completed.stderr.decode(errors="replace").strip() or f"exit code {completed.returncode}"
            return ProcessCleanup(status=CleanupStatus.UNVERIFIED, scope=scope, notes=(f"container cleanup gave no usable report: {detail}",))
        found, survivors = lines["found"], lines["survivors"]
        signals = []
        if found:
            signals.append(f"SIGTERM -> container pids {' '.join(found)}")
        if lines.get("sigkill"):
            signals.append(f"SIGKILL -> container pids {' '.join(lines['sigkill'])}")
        notes = (f"{len(found)} container process(es) of the run were still running after the docker exec client exited",) if found else ()
        return ProcessCleanup(
            status=CleanupStatus.FAILED if survivors else CleanupStatus.VERIFIED,
            scope=scope,
            leftover_after_exit=len(found),
            signals=tuple(signals),
            survivors=tuple(f"container pid {p}" for p in survivors),
            notes=notes,
        )

    def execute(self, spec: RunSpec) -> RunResult:
        if not spec.output_directory.is_dir():
            raise RunnerError(f"output directory does not exist: {spec.output_directory}")
        self.process_path(spec.output_directory)  # fail before starting if outputs would be lost
        stdout_path, stderr_path = output_paths(spec)
        outcome = run_process(
            self.build_argv(spec),
            cwd=spec.output_directory,
            env=self._client_env,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            timeout_s=spec.timeout_s,
            grace_s=self.terminate_grace_s,
        )
        if outcome.launch_error is None:
            outcome = replace(outcome, cleanup=_combine(outcome.cleanup, self.terminate_run_in_container(spec.run_id)))
        return result_from_outcome(spec, self.backend, outcome)

    def execute_plan(self, plan: ResolvedExecutionPlan) -> RunResult:
        """Execute a ``ResolvedExecutionPlan`` inside the container in one controlled shell session."""
        if not plan.host_output_directory.is_dir():
            raise RunnerError(f"output directory does not exist: {plan.host_output_directory}")
        self.process_path(plan.host_output_directory)
        stdout_path = plan.host_output_directory / STDOUT_FILE
        stderr_path = plan.host_output_directory / STDERR_FILE
        spec = RunSpec(
            run_id=plan.run_id,
            scenario_id=plan.scenario_id,
            seed=plan.seed,
            parameters=plan.parameters,
            simulation_repository=plan.host_output_directory,
            working_directory=plan.host_output_directory,
            output_directory=plan.host_output_directory,
            argv=(plan.shell, "-c", plan.rendered_session_script),
            environment=plan.environment,
            timeout_s=plan.timeout_s,
        )
        outcome = run_process(
            self.build_plan_argv(plan),
            cwd=plan.host_output_directory,
            env=self._client_env,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            timeout_s=plan.timeout_s,
            grace_s=plan.terminate_grace_s,
        )
        if outcome.launch_error is None:
            outcome = replace(outcome, cleanup=_combine(outcome.cleanup, self.terminate_run_in_container(plan.run_id)))
        return result_from_outcome(spec, self.backend, outcome)


def _combine(client: ProcessCleanup | None, container: ProcessCleanup) -> ProcessCleanup:
    """The run is clean only if both the local client tree and the container processes are."""
    parts = [c for c in (client, container) if c is not None]
    order = {CleanupStatus.FAILED: 2, CleanupStatus.UNVERIFIED: 1, CleanupStatus.VERIFIED: 0}
    status = max((c.status for c in parts), key=order.__getitem__)
    return ProcessCleanup(
        status=status,
        scope="; ".join(c.scope for c in parts),
        leftover_after_exit=sum(c.leftover_after_exit for c in parts),
        signals=tuple(s for c in parts for s in c.signals),
        survivors=tuple(s for c in parts for s in c.survivors),
        notes=tuple(n for c in parts for n in c.notes),
    )
