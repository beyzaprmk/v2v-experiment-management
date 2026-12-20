"""Versioned metric specifications (no metric is computed here).

Each definition references its inputs as ``<contract>.<field>``; loading fails if a referenced
field does not exist in that measurement contract, so definitions and contracts cannot drift
apart silently. A metric may only be implemented once its status is ``approved``.
"""

from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from contracts import registry
from domain.enums import MetricValidity
from domain.fields import Identifier, UtcDatetime
from errors import ConfigurationError

# Measurement contracts agreed with the simulation repository. None is confirmed yet
# (docs/architecture/contract_status.md), so no metric input can resolve.
MEASUREMENT_CONTRACTS: tuple[str, ...] = ()


class DefinitionStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"


class MetricDefinition(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    status: DefinitionStatus
    inputs: tuple[str, ...] = Field(min_length=1)
    calculation_method: str = Field(min_length=1)
    aggregation_window: str = Field(min_length=1)
    validity_conditions: tuple[str, ...] = Field(min_length=1)
    missing_data_behavior: str = Field(min_length=1)
    open_questions: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _approved_has_no_open_questions(self) -> "MetricDefinition":
        if self.status is DefinitionStatus.APPROVED and self.open_questions:
            raise ValueError(f"metric {self.metric_id} is approved but still has open questions")
        return self

    @property
    def computable(self) -> bool:
        return self.status is DefinitionStatus.APPROVED


class MetricCatalog(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    definitions_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    metrics: tuple[MetricDefinition, ...]

    @model_validator(mode="after")
    def _unique_and_resolvable(self) -> "MetricCatalog":
        ids = [metric.metric_id for metric in self.metrics]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate metric ids: {duplicates}")
        fields = {name: set(registry.load_schema(name)["properties"]) for name in MEASUREMENT_CONTRACTS}
        for metric in self.metrics:
            for reference in metric.inputs:
                contract, _, field = reference.partition(".")
                if contract not in fields or field not in fields[contract]:
                    raise ValueError(f"metric {metric.metric_id}: input {reference!r} is not a field of a measurement contract")
        return self

    def get(self, metric_id: str) -> MetricDefinition:
        for metric in self.metrics:
            if metric.metric_id == metric_id:
                return metric
        raise KeyError(metric_id)


def load_metric_catalog(path: Path | None = None) -> MetricCatalog:
    """Load the catalog shipped with the package, or the file at ``path``."""
    try:
        text = path.read_text(encoding="utf-8") if path else (
            resources.files("metrics") / "metric_definitions.yaml"
        ).read_text(encoding="utf-8")
        return MetricCatalog.model_validate(yaml.safe_load(text))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigurationError(f"invalid metric definitions: {exc}") from exc


class MetricRecord(BaseModel):
    """One run-linked metric result persisted in ``metric_results``.

    Missing or unavailable measurement inputs MUST be represented with
    ``validity=MetricValidity.INSUFFICIENT_DATA`` (or ``NOT_APPLICABLE`` / ``INVALID``),
    ``valid=False``, and ``value=None`` — never fabricated as 0.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_id: Identifier
    run_id: Identifier
    scenario_id: Identifier
    value: float | None = None
    unit: str = Field(min_length=1)
    valid: bool
    validity: MetricValidity
    calculation_method: str = Field(min_length=1)
    source_artifact: str | None = None
    definition_version: str = Field(default="1.0.0", min_length=1)
    calculation_version: str = Field(default="1.0.0", min_length=1)
    n_samples: int = Field(default=0, ge=0)
    n_missing: int = Field(default=0, ge=0)
    computed_at: UtcDatetime
    entity_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_validity_consistency(self) -> "MetricRecord":
        if (self.validity is MetricValidity.VALID) != self.valid:
            raise ValueError("valid must be True if and only if validity is 'valid'")
        if self.valid and self.value is None:
            raise ValueError("a valid metric result requires a numeric value")
        if not self.valid and self.value is not None:
            raise ValueError("an invalid or insufficient_data metric result must have value=None")
        return self
