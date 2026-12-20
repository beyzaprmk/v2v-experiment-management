"""Experiment definition files (YAML) — the manager's own experiment-configuration format.

Example::

    experiment_id: EXP-SCN001-BASELINE
    title: Baseline CACC repeatability
    objective: ...
    intended_use: ...         # NASA-STD-7009B [M&S 40]; optional, a missing record is reported later
    proposed_use: ...         # [M&S 22]
    setup_rationale: ...      # [M&S 25]
    retry_policy: {max_attempts: 2}
    configurations:
      - configuration_id: EXP-SCN001-BASELINE.C1
        scenario: ../scenarios/SCN-001.yaml   # relative to this file
        parameters: {}
        repetitions: {seeds: [0, 1, 2]}

Only identifiers, structure and references are defined here. No simulation parameter, value or
unit is introduced by this model.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from v2v_experiment_manager.domain.fields import FrozenJsonMapping, Identifier
from v2v_experiment_manager.domain.models import MAX_SEED


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CampaignSpec(_Strict):
    campaign_id: Identifier
    title: str = Field(min_length=1)
    objective: str | None = None
    comparison_methodology: str | None = None


class RetryPolicy(_Strict):
    """How many attempts (initial + retries) a repetition may have. Manual reruns are not counted."""

    max_attempts: int = Field(default=1, ge=1)


class RepetitionPlan(_Strict):
    seeds: tuple[int, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _valid_seeds(self) -> "RepetitionPlan":
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("repetition seeds must be unique within a configuration")
        if any(seed < 0 or seed > MAX_SEED for seed in self.seeds):
            raise ValueError(f"seeds must be between 0 and {MAX_SEED}")
        return self


class ConfigurationSpec(_Strict):
    configuration_id: Identifier
    scenario: Path
    description: str | None = None
    parameters: FrozenJsonMapping = Field(default_factory=dict)
    repetitions: RepetitionPlan


class ExperimentDefinition(_Strict):
    experiment_id: Identifier
    title: str = Field(min_length=1)
    objective: str = Field(min_length=1)
    campaign: CampaignSpec | None = None
    intended_use: str | None = None
    proposed_use: str | None = None
    setup_rationale: str | None = None
    reporting_information: str | None = None
    retry_policy: RetryPolicy = RetryPolicy()
    configurations: tuple[ConfigurationSpec, ...] = Field(min_length=1)
    requirements: tuple[Identifier, ...] = ()
    personnel: tuple[Identifier, ...] = ()

    @model_validator(mode="after")
    def _unique_configurations(self) -> "ExperimentDefinition":
        ids = [c.configuration_id for c in self.configurations]
        if len(set(ids)) != len(ids):
            raise ValueError("configuration_id values must be unique within an experiment")
        return self


def repetition_id(configuration_id: str, index: int) -> str:
    """Deterministic repetition identifier: ``<configuration_id>.rep<index, 3 digits>``."""
    return f"{configuration_id}.rep{index:03d}"
