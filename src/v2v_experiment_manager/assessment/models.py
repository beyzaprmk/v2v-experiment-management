"""Records supporting a NASA-STD-7009B-informed credibility assessment.

NASA-STD-7009B is used as a methodological reference only. These records hold evidence,
narrative and rationale per assessment topic; they intentionally contain **no numeric score**
and nothing here computes a credibility level or claims compliance.
"""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from v2v_experiment_manager.domain.enums import AssessmentTopic, ReviewStatus, UncertaintyType
from v2v_experiment_manager.domain.fields import Identifier, UtcDatetime
from v2v_experiment_manager.verification.models import EvidenceRef


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AssessmentRecord(_Frozen):
    """One piece of assessment narrative, linked to what it is about and to its evidence."""

    topic: AssessmentTopic
    statement: str = Field(min_length=1)
    rationale: str | None = None
    subject_run_id: Identifier | None = None
    subject_scenario_id: Identifier | None = None
    evidence: tuple[EvidenceRef, ...] = ()
    assessor: str = Field(min_length=1)
    assessed_at: UtcDatetime
    review_status: ReviewStatus = ReviewStatus.DRAFT

    @model_validator(mode="after")
    def _evidence_for_reviewed(self) -> "AssessmentRecord":
        if self.review_status is ReviewStatus.REVIEWED and not self.evidence:
            raise ValueError("a reviewed assessment record must reference evidence")
        return self


class UncertaintyRecord(_Frozen):
    source: str = Field(min_length=1)
    uncertainty_type: UncertaintyType
    characterization_method: str = Field(min_length=1)
    assumptions: str | None = None
    impact: str | None = None
    run_id: Identifier | None = None
    scenario_id: Identifier | None = None
    recorded_at: UtcDatetime
