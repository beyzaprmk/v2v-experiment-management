"""Enumerations shared across layers.

They live in the domain package (a stable boundary) so that the database layer can constrain
its columns without importing the verification, assessment or artifact modules.
"""

from enum import StrEnum


class RunStatus(StrEnum):
    """Lifecycle state of a run.

    ``CREATED`` and ``RUNNING`` are only valid in a manifest written *before* or *during*
    execution; a runner only ever returns one of the terminal states.
    """

    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    INTERRUPTED = "interrupted"


TERMINAL_STATUSES = frozenset(
    {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.TIMED_OUT, RunStatus.INTERRUPTED}
)


class BackendName(StrEnum):
    LOCAL = "local"
    DOCKER = "docker"


class ArtifactType(StrEnum):
    STDOUT = "stdout"
    STDERR = "stderr"
    EVENT_LOG = "event_log"
    MANAGER_EVENT_LOG = "manager_event_log"
    ANALYSIS = "analysis"
    OTHER = "other"


class ArtifactRole(StrEnum):
    RAW = "raw"          # simulation output, including captured stdout/stderr
    DERIVED = "derived"  # anything under analysis/


class VerificationMethod(StrEnum):
    TEST = "test"
    ANALYSIS = "analysis"
    INSPECTION = "inspection"
    DEMONSTRATION = "demonstration"


class VerificationScope(StrEnum):
    """Software verification is kept apart from simulation model verification and validation."""

    SOFTWARE_VERIFICATION = "software_verification"
    MODEL_VERIFICATION = "model_verification"
    MODEL_VALIDATION = "model_validation"


class VerificationOutcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    INCONCLUSIVE = "inconclusive"
    NOT_EXECUTED = "not_executed"
    NOT_APPLICABLE = "not_applicable"


class AssessmentTopic(StrEnum):
    INTENDED_USE = "intended_use"
    ASSUMPTIONS = "assumptions"
    LIMITATIONS = "limitations"
    DATA_PEDIGREE = "data_pedigree"
    INPUT_PEDIGREE = "input_pedigree"
    VERIFICATION = "verification"
    VALIDATION = "validation"
    UNCERTAINTY = "uncertainty"
    SENSITIVITY = "sensitivity"
    ROBUSTNESS = "robustness"
    TECHNICAL_REVIEW = "technical_review"
    PROCESS_AND_PRODUCT_MANAGEMENT = "process_and_product_management"
    RESULTS_ASSESSMENT = "results_assessment"
    TRACEABILITY = "traceability"


class ReviewStatus(StrEnum):
    DRAFT = "draft"
    REVIEWED = "reviewed"


class UncertaintyType(StrEnum):
    ALEATORY = "aleatory"
    EPISTEMIC = "epistemic"


class IssueSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class IssueStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    REJECTED = "rejected"
