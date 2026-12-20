"""Run manifest model (contract ``run_manifest``)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from v2v_experiment_manager.artifacts.index import ArtifactRecord
from v2v_experiment_manager.artifacts.quiescence import IntegrityAssessment
from v2v_experiment_manager.contracts.version import CONTRACT_VERSION
from v2v_experiment_manager.domain.fields import FrozenJsonMapping, Identifier, UtcDatetime
from v2v_experiment_manager.domain.models import (
    MAX_SEED,
    TERMINAL_STATUSES,
    BackendName,
    ExperimentScenario,
    RunAttempt,
    RunResult,
    RunSpec,
    RunStatus,
)
from v2v_experiment_manager.provenance.environment import EnvironmentSnapshot
from v2v_experiment_manager.provenance.git import GitProvenance

_SHA256 = r"^[0-9a-f]{64}$"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ScenarioRecord(_Frozen):
    scenario_id: Identifier
    name: str = Field(min_length=1)
    description: str
    configuration_version: str = Field(min_length=1)
    enabled: bool
    parameters: FrozenJsonMapping
    source_path: str | None = None
    source_sha256: str | None = Field(default=None, pattern=_SHA256)
    version_id: Identifier | None = None
    content_sha256: str | None = Field(default=None, pattern=_SHA256)

    @classmethod
    def from_scenario(
        cls, scenario: ExperimentScenario, *, source_path: str | None, source_sha256: str | None,
        version_id: str | None = None, content_sha256: str | None = None,
    ) -> "ScenarioRecord":
        return cls(
            scenario_id=scenario.scenario_id,
            name=scenario.name,
            description=scenario.description,
            configuration_version=scenario.configuration_version,
            enabled=scenario.enabled,
            parameters=scenario.parameters,
            source_path=source_path,
            source_sha256=source_sha256,
            version_id=version_id,
            content_sha256=content_sha256,
        )


class BackendInfo(_Frozen):
    name: BackendName
    details: FrozenJsonMapping = Field(default_factory=dict)


class SourceProvenance(_Frozen):
    manager: GitProvenance
    simulation: GitProvenance


class ConfigSourceRecord(_Frozen):
    path: str
    sha256: str = Field(pattern=_SHA256)


class ConfigurationRecord(_Frozen):
    sources: tuple[ConfigSourceRecord, ...]
    effective_sha256: str = Field(pattern=_SHA256)


class ContractsRecord(_Frozen):
    version: str
    schema_sha256: dict[str, str]


class RunManifest(_Frozen):
    contract_version: Literal["1.1.0"] = CONTRACT_VERSION
    run_id: Identifier
    scenario_id: Identifier
    seed: int = Field(ge=0, le=MAX_SEED)
    status: RunStatus
    attempt: RunAttempt
    created_at: UtcDatetime
    updated_at: UtcDatetime
    scenario: ScenarioRecord
    request: RunSpec
    result: RunResult | None = None
    backend: BackendInfo
    provenance: SourceProvenance
    environment: EnvironmentSnapshot
    configuration: ConfigurationRecord
    contracts: ContractsRecord
    artifacts: tuple[ArtifactRecord, ...] = ()
    integrity: IntegrityAssessment | None = None
    failure_reason: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "RunManifest":
        if (self.request.run_id, self.request.scenario_id, self.request.seed) != (
            self.run_id,
            self.scenario_id,
            self.seed,
        ):
            raise ValueError("request run_id/scenario_id/seed differ from the manifest")
        if self.scenario.scenario_id != self.scenario_id:
            raise ValueError("scenario.scenario_id differs from scenario_id")
        if (self.result is None) == (self.status in TERMINAL_STATUSES):
            raise ValueError("a result is required exactly when the status is terminal")
        if self.result is not None:
            if self.result.status != self.status or self.result.run_id != self.run_id:
                raise ValueError("result status/run_id differ from the manifest")
            if self.result.backend != self.backend.name:
                raise ValueError("result backend differs from backend.name")
        if any(artifact.run_id != self.run_id for artifact in self.artifacts):
            raise ValueError("artifact records must belong to this run")
        if self.updated_at < self.created_at:
            raise ValueError("updated_at precedes created_at")
        return self
