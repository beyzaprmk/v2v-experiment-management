"""Requirements, verification tests and results.

``VerificationScope`` keeps *software verification* (does this code do what it should?) apart
from *simulation model verification/validation* (does the simulation represent reality well
enough for its intended use?). A passing unit test of this package is evidence only for the
former.
"""

from pydantic import BaseModel, ConfigDict, Field

from domain.enums import VerificationMethod, VerificationOutcome, VerificationScope
from domain.fields import Identifier, UtcDatetime


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Requirement(_Frozen):
    requirement_id: Identifier
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    verification_method: VerificationMethod
    acceptance_criterion: str | None = None
    source: str | None = None


class VerificationTest(_Frozen):
    test_id: Identifier
    title: str = Field(min_length=1)
    scope: VerificationScope
    method: VerificationMethod
    requirement_ids: tuple[Identifier, ...] = Field(min_length=1)
    procedure: str = Field(min_length=1, description="How the test is executed, e.g. a pytest node id.")
    limitations: str | None = None


class EvidenceRef(_Frozen):
    kind: str = Field(pattern=r"^(run|artifact|scenario|file|test_report)$")
    ref: str = Field(min_length=1)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class VerificationResult(_Frozen):
    test_id: Identifier
    outcome: VerificationOutcome
    evaluated_at: UtcDatetime
    run_id: Identifier | None = None
    requirement_id: Identifier | None = None
    scenario_id: Identifier | None = None
    expected_result: str | None = None
    actual_result: str | None = None
    acceptance_criterion: str | None = None
    evidence: tuple[EvidenceRef, ...] = ()
    notes: str | None = None
    limitations: str | None = None
