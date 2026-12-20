"""Execution inside an existing, already running container via ``docker exec``.

This backend never creates, starts, stops or reconfigures containers, and it does not assume a
container name or any container path: everything comes from ``execution.docker``.

``docker exec`` cannot add volume mounts. Outputs therefore reach the host only through mounts
the container already has; ``path_mappings`` must describe them, and :meth:`check` compares
them with ``docker inspect`` before each run.

Known limitation: on timeout or interrupt the ``docker exec`` client process is terminated, but
Docker does not forward that to the process inside the container, which may keep running.
The ``RunResult`` states this explicitly.
"""

import json
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from v2v_experiment_manager.config.models import DockerConfig
from v2v_experiment_manager.domain.models import BackendName, RunResult, RunSpec
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.runner.process import run_process
from v2v_experiment_manager.runner.protocol import output_paths, result_from_outcome

# Variables the docker *client* needs on the host. They are not forwarded into the container.
CLIENT_ENVIRONMENT = ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY")

TIMEOUT_NOTE = "the docker exec client was terminated; the process inside the container may still be running"

CommandRunner = Callable[..., subprocess.CompletedProcess[bytes]]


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

    # -- configuration -----------------------------------------------------------------------

    def describe(self) -> Mapping[str, Any]:
        return {
            "executable": self.config.executable,
            "container": self.config.container,
            "exec_user": self.config.exec_user,
            "path_mappings": [{"host": str(m.host), "container": str(m.container)} for m in self.config.path_mappings],
            "terminate_grace_s": self.terminate_grace_s,
        }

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
        argv = [self.config.executable, "inspect", "--type", "container", self.config.container]
        try:
            completed = self._command_runner(argv, capture_output=True, env=self._client_env, timeout=30, check=False)
        except FileNotFoundError:
            raise RunnerError(f"docker executable {self.config.executable!r} not found") from None
        except subprocess.TimeoutExpired:
            raise RunnerError("docker inspect timed out") from None
        if completed.returncode != 0:
            message = completed.stderr.decode(errors="replace").strip()
            raise RunnerError(f"docker inspect {self.config.container!r} failed: {message}")
        try:
            data = json.loads(completed.stdout)
            return data[0]
        except (ValueError, LookupError, TypeError) as exc:
            raise RunnerError(f"unexpected docker inspect output: {exc}") from exc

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

    @staticmethod
    def _mount_covers(host: Path, container: PurePosixPath, destination: PurePosixPath, source: Path) -> bool:
        try:
            relative = container.relative_to(destination)
        except ValueError:
            return False
        return source.joinpath(*relative.parts).resolve() == host.resolve()

    # -- execution ---------------------------------------------------------------------------

    def build_argv(self, spec: RunSpec) -> list[str]:
        argv = [self.config.executable, "exec", "--workdir", str(self.process_path(spec.working_directory))]
        if self.config.exec_user:
            argv += ["--user", self.config.exec_user]
        for name, value in sorted(spec.environment.items()):
            argv += ["--env", f"{name}={value}"]
        return [*argv, self.config.container, *spec.argv]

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
        return result_from_outcome(spec, self.backend, outcome, termination_note=TIMEOUT_NOTE)
