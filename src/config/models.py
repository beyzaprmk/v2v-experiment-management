"""Typed application configuration (``configs/manager.yaml`` and overlays).

Application configuration (where data lives, how to execute) is deliberately separate from
experiment configuration (scenario files, see ``scenario.loader``).
"""

import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, field_validator, model_validator

from config.command_template import check_template
from domain.models import MAX_SEED, BackendName

# Environment variable names that must never be forwarded to a simulation or recorded.
SECRET_NAME_RE = re.compile(r"(PASSWORD|PASSWD|SECRET|TOKEN|CREDENTIAL|API_?KEY|PRIVATE_?KEY|AUTH|SESSION|COOKIE)", re.I)
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _check_env_names(names: list[str] | tuple[str, ...]) -> None:
    for name in names:
        if not ENV_NAME_RE.fullmatch(name):
            raise ValueError(f"invalid environment variable name {name!r}")
        if SECRET_NAME_RE.search(name):
            raise ValueError(f"environment variable {name!r} looks like a secret and may not be forwarded or recorded")


class StoragePathEntry(_Strict):
    path: Path

    @field_validator("path")
    @classmethod
    def _no_parent_refs(cls, value: Path) -> Path:
        if not value.is_absolute() and ".." in value.parts:
            raise ValueError(f"relative storage path may not contain '..': {value}")
        return value


class StorageLogsConfig(_Strict):
    """Configured log output locations for every system component."""

    manager: StoragePathEntry
    simulation: StoragePathEntry
    sumo: StoragePathEntry
    omnetpp: StoragePathEntry
    veins: StoragePathEntry
    cacc: StoragePathEntry
    communication: StoragePathEntry
    events: StoragePathEntry


class StorageConfig(_Strict):
    """Persistent data root and all configured category sub-locations.

    Relative entries are resolved against ``root``; absolute entries are preserved.
    Every category is required — no output path falls back to an implicit Python default.
    """

    root: Path
    database: StoragePathEntry
    experiments: StoragePathEntry
    logs: StorageLogsConfig
    telemetry: StoragePathEntry
    analysis: StoragePathEntry
    verification: StoragePathEntry
    manifests: StoragePathEntry
    integrity: StoragePathEntry
    archives: StoragePathEntry
    backups: StoragePathEntry
    temporary: StoragePathEntry

    @field_validator("root")
    @classmethod
    def _absolute_root(cls, value: Path) -> Path:
        if str(value) in {"", "."}:
            raise ValueError("storage.root is empty (is EXPERIMENT_DATA_PATH set?)")
        if not value.is_absolute():
            raise ValueError(f"storage.root must be an absolute path, got {str(value)!r}")
        return value

    def resolve(self, entry: StoragePathEntry) -> Path:
        return entry.path if entry.path.is_absolute() else (self.root / entry.path)

    def all_resolved_paths(self) -> list[tuple[str, Path]]:
        """Return ``(label, resolved_path)`` for the root and every configured storage category."""
        entries: list[tuple[str, Path]] = [
            ("storage.root", self.root),
            ("storage.database", self.resolve(self.database)),
            ("storage.experiments", self.resolve(self.experiments)),
            ("storage.telemetry", self.resolve(self.telemetry)),
            ("storage.analysis", self.resolve(self.analysis)),
            ("storage.verification", self.resolve(self.verification)),
            ("storage.manifests", self.resolve(self.manifests)),
            ("storage.integrity", self.resolve(self.integrity)),
            ("storage.archives", self.resolve(self.archives)),
            ("storage.backups", self.resolve(self.backups)),
            ("storage.temporary", self.resolve(self.temporary)),
        ]
        for name in ("manager", "simulation", "sumo", "omnetpp", "veins", "cacc", "communication", "events"):
            entries.append((f"storage.logs.{name}", self.resolve(getattr(self.logs, name))))
        return entries


class SimulationConfig(_Strict):
    repository_path: Path | None = None
    allow_dirty: bool = False

    @field_validator("repository_path", mode="before")
    @classmethod
    def _empty_is_none(cls, value: Any) -> Any:
        return None if value in ("", None) else value

    @field_validator("repository_path")
    @classmethod
    def _absolute(cls, value: Path | None) -> Path | None:
        if value is not None and not value.is_absolute():
            raise ValueError(f"simulation.repository_path must be absolute, got {str(value)!r}")
        return value


class PathMapping(_Strict):
    """How a host path is visible inside the container (must match the container's real mounts)."""

    host: Path
    container: PurePosixPath

    @model_validator(mode="after")
    def _absolute(self) -> "PathMapping":
        if not self.host.is_absolute() or not self.container.is_absolute():
            raise ValueError("path mapping host and container paths must both be absolute")
        return self


class DockerConfig(_Strict):
    executable: str = "docker"
    container: str = Field(min_length=1)
    # Host paths (output directory, working directory) are translated to container paths
    # through these mappings; they must describe mounts the container already has.
    path_mappings: tuple[PathMapping, ...] = Field(min_length=1)
    exec_user: str | None = None


class ExecutionConfig(_Strict):
    backend: BackendName
    timeout_s: PositiveFloat
    terminate_grace_s: PositiveFloat = 10.0
    # Before hashing, the run directory must be unchanged for quiescence_s (checked repeatedly,
    # at most quiescence_timeout_s). These are operational settings, not experiment parameters.
    quiescence_s: PositiveFloat = 1.0
    quiescence_timeout_s: PositiveFloat = 30.0
    command: tuple[str, ...] | None = None
    working_directory: Path = Path(".")
    environment_allowlist: tuple[str, ...] = ()
    environment: dict[str, str] = Field(default_factory=dict)
    docker: DockerConfig | None = None

    @field_validator("command")
    @classmethod
    def _command(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if value is not None:
            if not value or not value[0]:
                raise ValueError("execution.command must be a non-empty argument list")
            check_template(value)
        return value

    @field_validator("environment_allowlist")
    @classmethod
    def _allowlist(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        _check_env_names(value)
        return value

    @field_validator("environment")
    @classmethod
    def _fixed_env(cls, value: dict[str, str]) -> dict[str, str]:
        _check_env_names(tuple(value))
        return value

    @model_validator(mode="after")
    def _backend_settings(self) -> "ExecutionConfig":
        if self.backend is BackendName.DOCKER and self.docker is None:
            raise ValueError("execution.backend is 'docker' but execution.docker is not configured")
        return self


class DefaultsConfig(_Strict):
    parameters: dict[str, Any] = Field(default_factory=dict)
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED)


class LoggingConfig(_Strict):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    format: Literal["json", "text"] = "text"


class ProvenanceConfig(_Strict):
    expected_versions: dict[str, str] = Field(default_factory=dict)
    tool_version_commands: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    tool_timeout_s: PositiveFloat = 10.0

    @field_validator("tool_version_commands")
    @classmethod
    def _non_empty(cls, value: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
        for name, argv in value.items():
            if not argv:
                raise ValueError(f"tool_version_commands.{name} is empty")
        return value


class ConfigurationPathsConfig(_Strict):
    """Directory and default-reference settings for multi-user configuration resolution."""

    environments_dir: Path = Path("configs/environments")
    execution_profiles_dir: Path = Path("configs/execution-profiles")
    scenarios_dir: Path = Path("configs/scenarios")
    schemas_dir: Path = Path("configs/schemas")
    default_environment: str | None = None
    default_execution_profile: str | None = None

    @field_validator("default_environment", "default_execution_profile", mode="before")
    @classmethod
    def _empty_str_is_none(cls, value: Any) -> Any:
        return None if value in ("", None) else value


class AppConfig(_Strict):
    config_version: Literal[1]
    schema_version: str = "1.0.0"
    configuration: ConfigurationPathsConfig = ConfigurationPathsConfig()
    storage: StorageConfig
    simulation: SimulationConfig = SimulationConfig()
    execution: ExecutionConfig
    defaults: DefaultsConfig = DefaultsConfig()
    logging: LoggingConfig = LoggingConfig()
    provenance: ProvenanceConfig = ProvenanceConfig()
