"""Backend-neutral domain models of the experiment lifecycle.

Nothing here knows about Docker, subprocesses, SQL or file layouts.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, model_validator

from v2v_experiment_manager.contracts.version import CONTRACT_VERSION
from v2v_experiment_manager.domain.enums import TERMINAL_STATUSES, BackendName, RunStatus
from v2v_experiment_manager.domain.fields import (
    AbsolutePath,
    FrozenJsonMapping,
    FrozenStrMapping,
    Identifier,
    UtcDatetime,
)

MAX_SEED = 2**63 - 1


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ExperimentScenario(_Frozen):
    """An experiment scenario definition as loaded from a scenario YAML file."""

    scenario_id: Identifier
    name: str = Field(min_length=1)
    description: str = ""
    parameters: FrozenJsonMapping = Field(default_factory=dict)
    configuration_version: str = Field(min_length=1)
    enabled: bool = True


class RunSpec(_Frozen):
    """Immutable request to execute one simulation run.

    ``argv`` is the fully rendered command; it is passed to the operating system as an argument
    vector and never through a shell. All paths are host paths; backends that execute elsewhere
    (Docker) translate them explicitly.
    """

    contract_version: Literal["1.0.0"] = CONTRACT_VERSION
    run_id: Identifier
    scenario_id: Identifier
    seed: int = Field(ge=0, le=MAX_SEED)
    parameters: FrozenJsonMapping = Field(default_factory=dict)
    simulation_repository: AbsolutePath
    working_directory: AbsolutePath
    output_directory: AbsolutePath
    argv: tuple[str, ...] = Field(min_length=1)
    environment: FrozenStrMapping = Field(default_factory=dict)
    timeout_s: PositiveFloat


class RunResult(_Frozen):
    """Structured outcome of one execution; identical shape for every backend."""

    contract_version: Literal["1.0.0"] = CONTRACT_VERSION
    run_id: Identifier
    backend: BackendName
    status: RunStatus
    return_code: int | None
    duration_s: NonNegativeFloat
    timed_out: bool
    started_at: UtcDatetime
    ended_at: UtcDatetime
    stdout_path: Path
    stderr_path: Path
    manifest_path: Path | None = None
    artifact_paths: tuple[Path, ...] = ()
    failure_reason: str | None = None

    @model_validator(mode="after")
    def _check_consistency(self) -> "RunResult":
        if self.status not in TERMINAL_STATUSES:
            raise ValueError(f"a run result must have a terminal status, got {self.status}")
        if self.timed_out != (self.status is RunStatus.TIMED_OUT):
            raise ValueError("timed_out must be true exactly when status is 'timed_out'")
        if self.status is RunStatus.COMPLETED and self.return_code != 0:
            raise ValueError("status 'completed' requires return_code 0")
        if self.ended_at < self.started_at:
            raise ValueError("ended_at precedes started_at")
        return self


__all__ = [
    "BackendName",
    "ExperimentScenario",
    "MAX_SEED",
    "RunResult",
    "RunSpec",
    "RunStatus",
    "TERMINAL_STATUSES",
]
