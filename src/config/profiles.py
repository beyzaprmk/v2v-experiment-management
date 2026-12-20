"""Typed multi-user configuration profiles and immutable resolved execution plans.

Separates:
- User environment profiles (machine- and user-specific Docker, paths, shell init, GUI)
- Execution profiles (reusable simulation invocation procedures)
- Resolved execution plans (immutable, inspectable, secret-redacted pre-execution plans)
"""

import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, field_validator, model_validator

from config.models import ENV_NAME_RE, SECRET_NAME_RE, PathMapping
from domain.enums import BackendName
from domain.fields import Identifier

SUPPORTED_SCHEMA_VERSION = "1.0.0"

GuiProviderName = Literal["none", "x11", "novnc"]
ReusePolicy = Literal["reuse_existing", "require_running"]
LifecyclePolicy = Literal["external_managed", "never_stop"]

REDACTED = "***REDACTED***"

# Patterns for redacting inline secret assignments in shell scripts or command logs.
_SECRET_ASSIGN_RE = re.compile(
    r"(\b[A-Za-z_][A-Za-z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|CREDENTIAL|API_?KEY|PRIVATE_?KEY|AUTH|SESSION|COOKIE)[A-Za-z0-9_]*=)([^\s'\";&|]+|'[^']*'|\"[^\"]*\")",
    re.I,
)


def is_secret_name(name: str) -> bool:
    return bool(SECRET_NAME_RE.search(name))


def redact_environment(env: dict[str, str]) -> dict[str, str]:
    """Return a copy of ``env`` with any secret-looking variable values redacted."""
    return {k: (REDACTED if is_secret_name(k) else v) for k, v in env.items()}


def redact_text(text: str) -> str:
    """Redact inline secret assignments (e.g. ``API_TOKEN=...``) from rendered shell text."""
    return _SECRET_ASSIGN_RE.sub(rf"\1{REDACTED}", text)


class _StrictFrozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HostPlatformConfig(_StrictFrozen):
    os: Literal["macos", "linux", "windows", "any"] = "any"
    arch: str | None = None
    shell: str | None = None


class EnvironmentStorageConfig(_StrictFrozen):
    """Authoritative host and container experiment data roots for a user environment."""

    host_root: Path
    container_root: PurePosixPath | None = None

    @field_validator("host_root")
    @classmethod
    def _abs_host_root(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError(f"storage.host_root must be an absolute path, got {str(value)!r}")
        return value

    @field_validator("container_root", mode="before")
    @classmethod
    def _empty_container_is_none(cls, value: Any) -> Any:
        return None if value in ("", None) else value

    @field_validator("container_root")
    @classmethod
    def _abs_container_root(cls, value: PurePosixPath | None) -> PurePosixPath | None:
        if value is not None and not value.is_absolute():
            raise ValueError(f"storage.container_root must be an absolute POSIX path, got {str(value)!r}")
        return value


class EnvironmentSimulationConfig(_StrictFrozen):
    """Authoritative host and container simulation repository paths for a user environment."""

    host_repository_path: Path | None = None
    container_repository_path: PurePosixPath | None = None
    allow_dirty: bool | None = None

    @field_validator("host_repository_path", "container_repository_path", mode="before")
    @classmethod
    def _empty_is_none(cls, value: Any) -> Any:
        return None if value in ("", None) else value

    @field_validator("host_repository_path")
    @classmethod
    def _abs_host_repo(cls, value: Path | None) -> Path | None:
        if value is not None and not value.is_absolute():
            raise ValueError(f"simulation.host_repository_path must be absolute, got {str(value)!r}")
        return value

    @field_validator("container_repository_path")
    @classmethod
    def _abs_container_repo(cls, value: PurePosixPath | None) -> PurePosixPath | None:
        if value is not None and not value.is_absolute():
            raise ValueError(f"simulation.container_repository_path must be an absolute POSIX path, got {str(value)!r}")
        return value


class PathMapper:
    """Single canonical host <-> container path translator shared across all Manager components."""

    def __init__(self, mappings: tuple[PathMapping, ...] | list[PathMapping]) -> None:
        self.mappings: tuple[PathMapping, ...] = tuple(mappings)

    def host_to_container(self, host_path: Path) -> PurePosixPath | None:
        """Translate ``host_path`` through the longest matching host mount prefix, or return None."""
        host_path = Path(host_path)
        best: tuple[PathMapping, Path] | None = None
        for mapping in self.mappings:
            try:
                relative = host_path.relative_to(mapping.host)
            except ValueError:
                continue
            if best is None or len(mapping.host.parts) > len(best[0].host.parts):
                best = (mapping, relative)
        if best is None:
            return None
        mapping, relative = best
        return mapping.container.joinpath(*relative.parts)

    def container_to_host(self, container_path: PurePosixPath | str) -> Path | None:
        """Translate ``container_path`` through the longest matching container mount prefix, or return None."""
        target = PurePosixPath(container_path)
        best: tuple[PathMapping, PurePosixPath] | None = None
        for mapping in self.mappings:
            try:
                relative = target.relative_to(mapping.container)
            except ValueError:
                continue
            if best is None or len(mapping.container.parts) > len(best[0].container.parts):
                best = (mapping, relative)
        if best is None:
            return None
        mapping, relative = best
        return mapping.host.joinpath(*relative.parts)


class CommandStep(_StrictFrozen):
    """One ordered initialization or validation command step (Command pattern).

    Either ``argv`` (structured executable + arguments, no shell parsing) or ``shell``
    (shell-dependent command such as ``source``, ``export``, ``cd``) must be provided.
    """

    description: str = ""
    argv: tuple[str, ...] | None = None
    shell: str | None = None
    working_directory: str | None = None
    once_per_session: bool = False
    allow_failure: bool = False

    @model_validator(mode="after")
    def _exactly_one_command_form(self) -> "CommandStep":
        if (self.argv is None) == (self.shell is None):
            raise ValueError("command step must specify exactly one of 'argv' or 'shell'")
        if self.argv is not None and (not self.argv or not self.argv[0]):
            raise ValueError("command step 'argv' must be a non-empty list with a non-empty executable")
        if self.shell is not None and not self.shell.strip():
            raise ValueError("command step 'shell' must be non-empty")
        return self


class GuiConfig(_StrictFrozen):
    provider: GuiProviderName = "none"
    display: str | None = None
    xquartz_required: bool = False
    novnc_url: str | None = None
    novnc_port: int | None = Field(default=None, ge=1, le=65535)
    extra_env: dict[str, str] = Field(default_factory=dict)

    @field_validator("extra_env")
    @classmethod
    def _no_secret_env(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not ENV_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid environment variable name {name!r}")
            if is_secret_name(name):
                raise ValueError(f"gui.extra_env variable {name!r} looks like a secret and is forbidden")
        return value


class DockerEnvironmentConfig(_StrictFrozen):
    executable: str = Field(default="docker", min_length=1)
    container: str = Field(min_length=1)
    image: str | None = None
    reuse_policy: ReusePolicy = "reuse_existing"
    lifecycle_policy: LifecyclePolicy = "external_managed"
    working_directory: PurePosixPath
    exec_user: str | None = None
    path_mappings: tuple[PathMapping, ...] = ()
    mount_assumptions: tuple[str, ...] = ()

    @field_validator("working_directory")
    @classmethod
    def _abs_workdir(cls, value: PurePosixPath) -> PurePosixPath:
        if not value.is_absolute():
            raise ValueError(f"docker.working_directory must be an absolute POSIX path, got {str(value)!r}")
        return value


class UserEnvironmentProfile(_StrictFrozen):
    """Machine- and user-specific execution environment configuration."""

    id: Identifier
    schema_version: Literal["1.0.0"]
    description: str = ""
    backend: BackendName
    host_platform: HostPlatformConfig = HostPlatformConfig()
    storage: EnvironmentStorageConfig | None = None
    simulation: EnvironmentSimulationConfig | None = None
    shell: str = Field(default="/bin/bash", min_length=1)
    working_directory: str = Field(min_length=1)
    docker: DockerEnvironmentConfig | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    installation_paths: dict[str, str] = Field(default_factory=dict)
    dependency_versions: dict[str, str] = Field(default_factory=dict)
    gui: GuiConfig = GuiConfig()
    init_steps: tuple[CommandStep, ...] = ()
    validation_commands: tuple[CommandStep, ...] = ()
    protected_keys: tuple[str, ...] = ("docker", "backend", "shell", "gui", "installation_paths", "storage", "simulation")

    @field_validator("environment")
    @classmethod
    def _check_env(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not ENV_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid environment variable name {name!r}")
            if is_secret_name(name):
                raise ValueError(f"environment variable {name!r} looks like a secret and may not be stored in profiles")
        return value

    def effective_path_mappings(self) -> tuple[PathMapping, ...]:
        """Return effective Docker path mappings (preserving explicit mounts)."""
        if self.docker is None:
            return ()
        mappings = list(self.docker.path_mappings)
        if self.storage is not None and self.storage.container_root is not None:
            mapper = PathMapper(mappings)
            mapped = mapper.host_to_container(self.storage.host_root)
            if mapped is None:
                mappings.append(PathMapping(host=self.storage.host_root, container=self.storage.container_root))
        return tuple(mappings)

    def path_mapper(self) -> PathMapper:
        return PathMapper(self.effective_path_mappings())

    @model_validator(mode="after")
    def _require_docker_when_docker_backend(self) -> "UserEnvironmentProfile":
        if self.backend is BackendName.DOCKER and self.docker is None:
            raise ValueError("backend is 'docker' but 'docker' configuration is missing")
        if self.backend is BackendName.DOCKER and self.storage is not None and self.storage.container_root is not None:
            assert self.docker is not None
            if self.docker.path_mappings:
                mapped = PathMapper(self.docker.path_mappings).host_to_container(self.storage.host_root)
                if mapped is not None and mapped != self.storage.container_root:
                    raise ValueError(
                        f"storage.container_root ({self.storage.container_root}) conflicts with "
                        f"docker.path_mappings translation of storage.host_root ({mapped})"
                    )
        return self


class ExecutionCommand(_StrictFrozen):
    """Structured simulation startup command (explicit executable + arguments, or shell)."""

    executable: str | None = None
    arguments: tuple[str, ...] = ()
    shell: str | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "ExecutionCommand":
        if (self.executable is None) == (self.shell is None):
            raise ValueError("command must specify exactly one of 'executable' or 'shell'")
        if self.executable is not None and not self.executable.strip():
            raise ValueError("command.executable must be non-empty")
        if self.shell is not None and not self.shell.strip():
            raise ValueError("command.shell must be non-empty")
        return self

    def as_argv(self) -> tuple[str, ...] | None:
        if self.executable is None:
            return None
        return (self.executable, *self.arguments)


class TerminationPolicy(_StrictFrozen):
    signal: Literal["SIGTERM", "SIGINT"] = "SIGTERM"
    grace_s: PositiveFloat = 10.0
    kill_descendants: bool = True


class ProfileLoggingConfig(_StrictFrozen):
    capture_stdout: bool = True
    capture_stderr: bool = True
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"


class ExecutionProfile(_StrictFrozen):
    """Reusable procedure defining how a simulation is initialized and invoked."""

    id: Identifier
    schema_version: Literal["1.0.0"]
    description: str = ""
    environment: Identifier | None = None
    backend: BackendName | None = None
    working_directory: str | None = None
    output_directory: str | None = None
    gui_mode: GuiProviderName = "none"
    timeout_s: PositiveFloat | None = None
    terminate_grace_s: PositiveFloat | None = None
    termination_policy: TerminationPolicy = TerminationPolicy()
    logging: ProfileLoggingConfig = ProfileLoggingConfig()
    environment_overrides: dict[str, str] = Field(default_factory=dict)
    init_steps: tuple[CommandStep, ...] = ()
    validation_commands: tuple[CommandStep, ...] = ()
    command: ExecutionCommand

    @field_validator("environment_overrides")
    @classmethod
    def _check_env_overrides(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not ENV_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid environment variable name {name!r}")
            if is_secret_name(name):
                raise ValueError(f"environment_overrides variable {name!r} looks like a secret and is forbidden")
        return value


class PreflightCheckResult(_StrictFrozen):
    """Outcome of a single preflight validation check."""

    name: str
    passed: bool
    message: str
    remediation: str | None = None


class ResolvedExecutionPlan(_StrictFrozen):
    """Immutable, inspectable, secret-redacted execution plan built before starting a simulation."""

    run_id: Identifier
    scenario_id: Identifier
    scenario_version: str
    seed: int = Field(ge=0)
    environment_id: Identifier
    execution_profile_id: Identifier
    backend: BackendName
    docker_executable: str | None = None
    docker_container: str | None = None
    docker_image: str | None = None
    docker_exec_user: str | None = None
    docker_path_mappings: tuple[PathMapping, ...] = ()
    container_working_directory: str | None = None
    shell: str
    init_steps: tuple[CommandStep, ...] = ()
    validation_commands: tuple[CommandStep, ...] = ()
    environment: dict[str, str] = Field(default_factory=dict)
    gui_provider: GuiProviderName = "none"
    gui_settings: dict[str, Any] = Field(default_factory=dict)
    final_executable: str | None = None
    final_arguments: tuple[str, ...] = ()
    final_shell_command: str | None = None
    effective_working_directory: str
    output_directory: str
    host_output_directory: Path
    execution_request_path: str | None = None
    execution_request: dict[str, Any] | None = None
    host_storage_root: Path | None = None
    container_storage_root: str | None = None
    host_simulation_repository: Path | None = None
    timeout_s: PositiveFloat
    terminate_grace_s: PositiveFloat
    dependency_versions: dict[str, str] = Field(default_factory=dict)
    parameters: dict[str, Any] = Field(default_factory=dict)
    validation_results: tuple[PreflightCheckResult, ...] = ()
    rendered_session_script: str = ""

    def redacted_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dict with secrets redacted."""
        data = self.model_dump(mode="json")
        data["environment"] = redact_environment(self.environment)
        data["rendered_session_script"] = redact_text(self.rendered_session_script)
        return data
