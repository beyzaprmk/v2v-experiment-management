"""Structured event model (contract ``simulation_event``)."""

import uuid
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from v2v_experiment_manager.domain.fields import FrozenJsonMapping, Identifier, UtcDatetime


class Severity(StrEnum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class SimulationEvent(BaseModel):
    """One event. ``simulation_time`` (simulated seconds) and ``wall_time`` (UTC) are independent."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex, min_length=1, max_length=128)
    run_id: Identifier
    scenario_id: Identifier | None = None
    simulation_time: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    wall_time: UtcDatetime | None = None
    component: str = Field(min_length=1)
    event_type: str = Field(pattern=r"^[a-z][a-z0-9_.]*$")
    vehicle_id: str | None = None
    message_id: str | int | None = None
    severity: Severity = Severity.INFO
    payload: FrozenJsonMapping = Field(default_factory=dict)

    @model_validator(mode="after")
    def _has_timestamp(self) -> "SimulationEvent":
        if self.simulation_time is None and self.wall_time is None:
            raise ValueError("an event needs simulation_time, wall_time or both")
        return self
