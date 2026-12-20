"""Loading experiment scenario definitions (experiment configuration, separate from app config).

A scenario file is YAML with exactly the fields of ``domain.models.ExperimentScenario``::

    scenario_id: SCN-001
    name: Baseline CACC
    description: ...
    configuration_version: "1"
    enabled: true
    parameters: {...}          # simulation-specific; merged over defaults.parameters
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from v2v_experiment_manager.config.loader import read_yaml_mapping
from v2v_experiment_manager.domain.models import ExperimentScenario
from v2v_experiment_manager.errors import ConfigurationError


@dataclass(frozen=True)
class LoadedScenario:
    scenario: ExperimentScenario
    source_path: Path | None
    source_sha256: str | None


def load_scenario(path: Path) -> LoadedScenario:
    data = read_yaml_mapping(path)
    try:
        scenario = ExperimentScenario.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ConfigurationError(f"invalid scenario file {path}: {details}") from None
    return LoadedScenario(scenario, path.resolve(), hashlib.sha256(path.read_bytes()).hexdigest())


def load_scenarios(directory: Path) -> list[LoadedScenario]:
    """Load every ``*.yaml``/``*.yml`` file of ``directory`` (sorted); scenario IDs must be unique."""
    if not directory.is_dir():
        raise ConfigurationError(f"scenario directory does not exist: {directory}")
    loaded = [load_scenario(p) for p in sorted([*directory.glob("*.yaml"), *directory.glob("*.yml")])]
    seen: dict[str, Path | None] = {}
    for item in loaded:
        sid = item.scenario.scenario_id
        if sid in seen:
            raise ConfigurationError(f"duplicate scenario_id {sid!r} in {seen[sid]} and {item.source_path}")
        seen[sid] = item.source_path
    return loaded
