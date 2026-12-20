"""Backend-neutral domain models of the experiment lifecycle.

Nothing here knows about Docker, subprocesses, SQL or file layouts.
"""

from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, field_validator, model_validator

from contracts.version import CONTRACT_VERSION
from domain.enums import (
    TERMINAL_STATUSES,
    AttemptReason,
    BackendName,
    CleanupStatus,
    RunKind,
    RunStatus,
)
from domain.fields import (
    AbsolutePath,
    FrozenJsonMapping,
    FrozenStrMapping,
    Identifier,
    UtcDatetime,
)

MAX_SEED = 2**63 - 1


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ScenarioSimulationTarget(_Frozen):
    """Declarative OMNeT++ simulation target for a scenario (no scenario-specific code)."""

    ini_file: str = Field(min_length=1)
    config_name: str = Field(min_length=1)

    @field_validator("ini_file")
    @classmethod
    def _relative_safe_ini(cls, value: str) -> str:
        p = PurePosixPath(value)
        if p.is_absolute() or ".." in p.parts:
            raise ValueError(f"simulation.ini_file must be a relative path without '..': {value!r}")
        return value


class ScenarioEvidenceRequirements(_Frozen):
    """Declarative evidence expectations for a scenario."""

    required_artifact_types: tuple[str, ...] = ()
    required_telemetry_groups: tuple[str, ...] = ()
    optional_telemetry_groups: tuple[str, ...] = ()


class ExperimentScenario(_Frozen):
    """An experiment scenario definition as loaded from a scenario YAML file."""

    schema_version: str | None = None
    scenario_id: Identifier
    name: str = Field(min_length=1)
    description: str = ""
    simulation: ScenarioSimulationTarget | None = None
    parameters: FrozenJsonMapping = Field(default_factory=dict)
    evidence: ScenarioEvidenceRequirements = ScenarioEvidenceRequirements()
    configuration_version: str = Field(min_length=1)
    enabled: bool = True
    execution_profile: Identifier | None = None


class RunSpec(_Frozen):
    """Immutable request to execute one simulation run.

    ``argv`` is the fully rendered command; it is passed to the operating system as an argument
    vector and never through a shell. All paths are host paths; backends that execute elsewhere
    (Docker) translate them explicitly.
    """

    contract_version: Literal["1.1.0"] = CONTRACT_VERSION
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


class ProcessCleanup(_Frozen):
    """What was found and done after the main process of a run exited, and whether it is proven gone."""

    status: CleanupStatus
    scope: str = Field(min_length=1, description="What the cleanup covered, e.g. the local process group.")
    leftover_after_exit: int = Field(default=0, ge=0)
    signals: tuple[str, ...] = ()
    survivors: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _survivors_mean_failure(self) -> "ProcessCleanup":
        if self.survivors and self.status is not CleanupStatus.FAILED:
            raise ValueError("a cleanup with survivors must have status 'failed'")
        return self


class RunAttempt(_Frozen):
    """Where a run sits in the experiment structure. Non-scientific runs carry only ``run_kind``."""

    run_kind: RunKind
    experiment_id: Identifier | None = None
    configuration_id: Identifier | None = None
    repetition_id: Identifier | None = None
    repetition_index: int | None = Field(default=None, ge=0)
    attempt_number: int | None = Field(default=None, ge=1)
    attempt_reason: AttemptReason | None = None
    previous_run_id: Identifier | None = None
    rationale: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "RunAttempt":
        linked = (self.experiment_id, self.configuration_id, self.repetition_id, self.repetition_index,
                  self.attempt_number, self.attempt_reason)
        if self.run_kind is RunKind.SCIENTIFIC:
            if any(value is None for value in linked):
                raise ValueError("a scientific run requires experiment, configuration, repetition and attempt")
            if (self.attempt_reason is AttemptReason.INITIAL) != (self.previous_run_id is None):
                raise ValueError("exactly the non-initial attempts reference a previous run")
            if (self.attempt_reason is AttemptReason.INITIAL) != (self.attempt_number == 1):
                raise ValueError("attempt 1 is the initial attempt, and only it")
            if self.attempt_reason is AttemptReason.MANUAL_RERUN and not (self.rationale or "").strip():
                raise ValueError("a manual rerun requires a rationale")
        elif any(value is not None for value in (*linked, self.previous_run_id)):
            raise ValueError(f"a {self.run_kind.value} run does not belong to an experiment repetition")
        return self


class RunResult(_Frozen):
    """Structured outcome of one execution; identical shape for every backend."""

    contract_version: Literal["1.1.0"] = CONTRACT_VERSION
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
    process_cleanup: ProcessCleanup | None = None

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
    "AttemptReason",
    "BackendName",
    "CleanupStatus",
    "ProcessCleanup",
    "RunAttempt",
    "RunKind",
    "ExperimentScenario",
    "MAX_SEED",
    "RunResult",
    "RunSpec",
    "RunStatus",
    "TERMINAL_STATUSES",
]
