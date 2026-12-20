"""Load, merge, expand and validate application configuration files.

Several YAML files may be given; later files override earlier ones key by key
(``configs/manager.yaml`` + ``configs/environment/docker.yaml``). ``${VAR}`` and
``${VAR:-default}`` in string values are expanded from the environment *after* merging; an
unset variable without default is an error.
"""

import hashlib
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from v2v_experiment_manager.config.models import AppConfig
from v2v_experiment_manager.errors import ConfigurationError

_ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


@dataclass(frozen=True)
class ConfigSource:
    path: Path
    sha256: str


@dataclass(frozen=True)
class LoadedConfig:
    config: AppConfig
    sources: tuple[ConfigSource, ...]
    effective_sha256: str


def read_yaml_mapping(path: Path) -> dict[str, Any]:
    """Read a YAML file whose top level must be a mapping; raise ``ConfigurationError`` otherwise."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigurationError(f"configuration file not found: {path}") from None
    except OSError as exc:
        raise ConfigurationError(f"cannot read configuration file {path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        problem = getattr(exc, "problem", None) or str(exc)
        raise ConfigurationError(f"invalid YAML in {path}{where}: {problem}") from exc
    if data is None:
        raise ConfigurationError(f"configuration file is empty: {path}")
    if not isinstance(data, dict):
        raise ConfigurationError(f"top level of {path} must be a mapping, got {type(data).__name__}")
    return data


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge mappings; non-mapping values (including lists) are replaced."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def expand_env(value: Any, environ: Mapping[str, str], _path: str = "") -> Any:
    """Expand ``${VAR}`` / ``${VAR:-default}`` in all strings of a nested structure."""
    if isinstance(value, Mapping):
        return {k: expand_env(v, environ, f"{_path}.{k}" if _path else str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [expand_env(v, environ, f"{_path}[{i}]") for i, v in enumerate(value)]
    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            if name in environ:
                return environ[name]
            if default is not None:
                return default
            raise ConfigurationError(f"{_path}: environment variable {name} is not set (referenced as {match.group(0)})")

        return _ENV_REF_RE.sub(replace, value)
    return value


def _format_validation_error(exc: ValidationError) -> str:
    lines = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "<root>"
        lines.append(f"  {location}: {error['msg']}")
    return "invalid configuration:\n" + "\n".join(lines)


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def load_app_config(
    paths: Sequence[Path],
    *,
    environ: Mapping[str, str] | None = None,
    forbidden_storage_parent: Path | None = None,
) -> LoadedConfig:
    """Load and validate the application configuration.

    ``forbidden_storage_parent`` is normally the experiment manager's own Git work tree:
    persistent data configured inside it is rejected.
    """
    if not paths:
        raise ConfigurationError("no configuration file given")
    environ = os.environ if environ is None else environ

    merged: dict[str, Any] = {}
    sources = []
    for path in paths:
        data = read_yaml_mapping(path)
        sources.append(ConfigSource(path=path.resolve(), sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        merged = deep_merge(merged, data)

    canonical = json.dumps(merged, sort_keys=True, separators=(",", ":"), default=str)
    effective_sha256 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    try:
        config = AppConfig.model_validate(expand_env(merged, environ))
    except ValidationError as exc:
        raise ConfigurationError(_format_validation_error(exc)) from None

    storage = config.storage
    if forbidden_storage_parent is not None:
        for label, location in [("storage.root", storage.root)] + [
            (f"storage.{name}", storage.resolve(getattr(storage, name)))
            for name in ("database", "experiments", "archives", "backups", "temporary")
        ]:
            if _is_within(location, forbidden_storage_parent):
                raise ConfigurationError(
                    f"{label} ({location}) is inside the repository {forbidden_storage_parent}; "
                    "persistent experiment data must be stored outside Git repositories"
                )
    return LoadedConfig(config=config, sources=tuple(sources), effective_sha256=effective_sha256)
