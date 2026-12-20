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


# -- EM-FOUNDATION-003 / EM-DOMAIN-001 ------------------------------------------------------------


class CleanupStatus(StrEnum):
    """Whether every process belonging to a run was shown to have terminated."""

    VERIFIED = "verified"      # nothing of the run is left running (checked, not assumed)
    FAILED = "failed"          # at least one process of the run survived termination
    UNVERIFIED = "unverified"  # termination could not be checked (for example the process table was unreadable)


class IntegrityStatus(StrEnum):
    """Whether the artifact hashes describe the final, quiescent state of the run directory."""

    VERIFIED = "verified"
    UNVERIFIED = "unverified"


class RunKind(StrEnum):
    """A scientific run belongs to an experiment repetition; the other kinds never do."""

    SCIENTIFIC = "scientific"
    INFRASTRUCTURE_VALIDATION = "infrastructure_validation"  # checks the toolchain/manager, not the model
    AD_HOC = "ad_hoc"                                        # exploratory execution of a scenario file


class AttemptReason(StrEnum):
    INITIAL = "initial"            # first attempt of a repetition
    RETRY = "retry"                # repeats a failed, timed-out or interrupted attempt (retry policy applies)
    MANUAL_RERUN = "manual_rerun"  # repeats an attempt on request, with a recorded rationale


RETRYABLE_STATUSES = frozenset({RunStatus.FAILED, RunStatus.TIMED_OUT, RunStatus.INTERRUPTED})


# -- measurement ingestion and metrics -------------------------------------------------------------


class IngestionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    SUCCEEDED_WITH_DIAGNOSTICS = "succeeded_with_diagnostics"  # stored, but with recorded data-quality findings
    FAILED = "failed"                                          # nothing was stored except the diagnostics


class DiagnosticSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class MeasurementKind(StrEnum):
    VECTOR = "vector"  # OMNeT++ output vector: (event, simulation time, value) samples
    SCALAR = "scalar"  # OMNeT++ output scalar: one value per run


class SampleQuality(StrEnum):
    OK = "ok"
    INVALID_VALUE = "invalid_value"  # not a finite number; ``value`` is NULL and ``raw_value`` keeps the text


class MetricValidity(StrEnum):
    VALID = "valid"
    INVALID = "invalid"                      # a validity condition of the definition failed
    NOT_APPLICABLE = "not_applicable"        # the definition does not apply (e.g. TTC with no closing samples)
    INSUFFICIENT_DATA = "insufficient_data"  # required inputs are missing


class MessageSource(StrEnum):
    MANAGER = "manager"
    PROCESS_STDERR = "process_stderr"
    SIMULATION_LOG = "simulation_log"


class MessageSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    UNCLASSIFIED = "unclassified"  # the source does not state a severity; none is assigned


# -- verification, validation and NASA-STD-7009B records -------------------------------------------


class RequirementKind(StrEnum):
    PROJECT = "project"
    MODEL = "model"
    SCENARIO = "scenario"
    SOFTWARE = "software"


class VerificationKind(StrEnum):
    UNIT = "unit"
    INTEGRATION = "integration"
    REGRESSION = "regression"
    END_TO_END = "end_to_end"
    NUMERICAL = "numerical"  # numerical / solution verification


class ValidationKind(StrEnum):
    CONCEPTUAL = "conceptual"  # design adequacy (NASA-STD-7009B 4.2.5.2 a); needs no referent data
    EMPIRICAL = "empirical"    # comparison with referent data (4.2.5.2 b); referent evidence is mandatory


class CriterionCategory(StrEnum):
    """NASA-STD-7009B [M&S 43] a-e."""

    VERIFICATION = "verification"
    VALIDATION = "validation"
    UNCERTAINTY = "uncertainty"
    SENSITIVITY = "sensitivity"
    ASSESSMENT_LEVEL_THRESHOLD = "assessment_level_threshold"


class ComparisonOperator(StrEnum):
    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="
    EQ = "=="


class ApprovalStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class UncertaintyScope(StrEnum):
    """NASA-STD-7009B [M&S 28]/[M&S 29] a-c."""

    INPUT = "input"
    OUTPUT = "output"
    DERIVED = "derived"


class EstimateKind(StrEnum):
    """NASA-STD-7009B [M&S 33] a-c."""

    QUANTITATIVE = "quantitative"
    QUALITATIVE = "qualitative"
    NONE_AVAILABLE = "none_available"


class AssessmentKind(StrEnum):
    CAPABILITY = "capability"  # [M&S 48]
    RESULTS = "results"        # [M&S 31]


class AssessmentFactor(StrEnum):
    # [M&S 48] a-e
    DATA_PEDIGREE = "data_pedigree"
    VERIFICATION = "verification"
    VALIDATION = "validation"
    DEVELOPMENT_TECHNICAL_REVIEW = "development_technical_review"
    DEVELOPMENT_PROCESS_PRODUCT_MANAGEMENT = "development_process_product_management"
    # [M&S 31] a-f
    USE_ASSESSMENT = "use_assessment"
    INPUT_PEDIGREE = "input_pedigree"
    UNCERTAINTY_CHARACTERIZATION = "uncertainty_characterization"
    RESULTS_ROBUSTNESS = "results_robustness"
    USE_ANALYSIS_TECHNICAL_REVIEW = "use_analysis_technical_review"
    USE_PROCESS_PRODUCT_MANAGEMENT = "use_process_product_management"


CAPABILITY_FACTORS = (
    AssessmentFactor.DATA_PEDIGREE, AssessmentFactor.VERIFICATION, AssessmentFactor.VALIDATION,
    AssessmentFactor.DEVELOPMENT_TECHNICAL_REVIEW, AssessmentFactor.DEVELOPMENT_PROCESS_PRODUCT_MANAGEMENT,
)
RESULTS_FACTORS = (
    AssessmentFactor.USE_ASSESSMENT, AssessmentFactor.INPUT_PEDIGREE, AssessmentFactor.UNCERTAINTY_CHARACTERIZATION,
    AssessmentFactor.RESULTS_ROBUSTNESS, AssessmentFactor.USE_ANALYSIS_TECHNICAL_REVIEW,
    AssessmentFactor.USE_PROCESS_PRODUCT_MANAGEMENT,
)


class ReviewPhase(StrEnum):
    DEVELOPMENT = "development"
    MANAGEMENT = "management"
    USE = "use"


class FindingStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class PersonnelRole(StrEnum):
    """NASA-STD-7009B [M&S 37]."""

    DEVELOPER = "developer"
    USER = "user"
    OPERATOR = "operator"
    ANALYST = "analyst"


class RiskTopic(StrEnum):
    """NASA-STD-7009B [M&S 49] topics a-k (the list is 'not limited to', hence OTHER)."""

    CRITICALITY = "criticality"
    TECHNICAL_REVIEW_FINDINGS = "technical_review_findings"
    DEFECTS = "defects"
    CAVEATS = "caveats"
    UNCERTAINTY = "uncertainty"
    UNCERTAINTY_PROCESSES = "uncertainty_processes"
    CAPABILITY_ASSESSMENT = "capability_assessment"
    RESULTS_ASSESSMENT = "results_assessment"
    QUALIFICATIONS = "qualifications"
    RELEASE_DIFFERENCES = "release_differences"
    USE_DIFFERENCES = "use_differences"
    OTHER = "other"


class RiskDecision(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    NOT_ACCEPTED = "not_accepted"


class CaveatCategory(StrEnum):
    """NASA-STD-7009B [M&S 32] a-h."""

    UNACHIEVED_ACCEPTANCE_CRITERION = "unachieved_acceptance_criterion"
    ASSUMPTION_VIOLATION = "assumption_violation"
    LIMIT_VIOLATION = "limit_violation"
    EXECUTION_MESSAGE = "execution_message"
    UNFAVORABLE_USE_ASSESSMENT = "unfavorable_use_assessment"
    SETUP_ISSUE = "setup_issue"
    WAIVER = "waiver"
    OUTSTANDING_DEFECT = "outstanding_defect"


class ImpactStatus(StrEnum):
    NOT_ASSESSED = "not_assessed"  # recorded automatically; the qualitative impact estimate is still owed
    ASSESSED = "assessed"


class IssueKind(StrEnum):
    DEFECT = "defect"
    PROBLEM = "problem"
    DEVIATION = "deviation"
    WAIVER = "waiver"


class EvidenceKind(StrEnum):
    RAW_OUTPUT = "raw_output"
    LOG = "log"
    CONFIGURATION = "configuration"
    TEST_RESULT = "test_result"
    VALIDATION_DATASET = "validation_dataset"
    ANALYSIS_OUTPUT = "analysis_output"
    TECHNICAL_REVIEW = "technical_review"
    DEFECT_RECORD = "defect_record"
    SOURCE_REVISION = "source_revision"
    STANDARD_TEXT = "standard_text"
    OTHER = "other"


class Applicability(StrEnum):
    YES = "yes"
    NO = "no"
    UNDETERMINED = "undetermined"
