"""SQLAlchemy models (schema revisions 0001 and 0002, see ``db/migrations/versions``).

Design rules:

* SQLite stores metadata and relationships only; high-volume measurements stay in run files
  and are referenced through ``artifacts``.
* Wall-clock timestamps are stored as fixed-width ISO 8601 UTC text
  (``YYYY-MM-DDTHH:MM:SS.ffffffZ``), so they sort correctly as text. Simulation time is never
  stored in these columns.
* Allowed status values are enforced with named CHECK constraints derived from the shared
  domain enums.
* JSON columns hold structured, already validated documents (parameters, evidence lists).
* Revision 0002 (EM-DOMAIN-001 ... EM-VV-001) adds the experiment structure, measurements,
  metrics, V&V and NASA-STD-7009B records. Measurement samples are stored in the database
  (one row per sample) so that metrics can reference the exact samples they used; the raw
  files remain the primary, immutable evidence. Evidence tables are append-only: SQLite
  triggers created by the migration (``IMMUTABLE_TABLES``) reject UPDATE and DELETE.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from v2v_experiment_manager.domain.enums import (
    CAPABILITY_FACTORS,
    RESULTS_FACTORS,
    Applicability,
    ApprovalStatus,
    ArtifactRole,
    ArtifactType,
    AssessmentFactor,
    AssessmentKind,
    AssessmentTopic,
    AttemptReason,
    BackendName,
    CaveatCategory,
    CleanupStatus,
    ComparisonOperator,
    CriterionCategory,
    DiagnosticSeverity,
    EstimateKind,
    EvidenceKind,
    FindingStatus,
    ImpactStatus,
    IngestionStatus,
    IntegrityStatus,
    IssueKind,
    IssueSeverity,
    IssueStatus,
    MeasurementKind,
    MessageSeverity,
    MessageSource,
    MetricValidity,
    PersonnelRole,
    RequirementKind,
    ReviewPhase,
    ReviewStatus,
    RiskDecision,
    RiskTopic,
    RunKind,
    RunStatus,
    SampleQuality,
    UncertaintyScope,
    UncertaintyType,
    ValidationKind,
    VerificationKind,
    VerificationMethod,
    VerificationOutcome,
    VerificationScope,
)
from v2v_experiment_manager.utils.time import ensure_utc

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

_UTC_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


class UTCDateTime(TypeDecorator[datetime]):
    """Aware datetime <-> fixed-width UTC text; naive datetimes are rejected."""

    impl = String(27)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> str | None:
        return None if value is None else ensure_utc(value).strftime(_UTC_FORMAT)

    def process_result_value(self, value: str | None, dialect: Dialect) -> datetime | None:
        return None if value is None else datetime.fromisoformat(value)


def _in(column: str, enum: type[StrEnum], name: str | None = None) -> CheckConstraint:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return CheckConstraint(f"{column} IN ({values})", name=name or f"{column}_valid")


def _in_or_null(column: str, enum: type[StrEnum] | tuple[StrEnum, ...], name: str | None = None) -> CheckConstraint:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return CheckConstraint(f"{column} IS NULL OR {column} IN ({values})", name=name or f"{column}_valid")


def _exactly_one(name: str, *columns: str) -> CheckConstraint:
    total = " + ".join(f"({c} IS NOT NULL)" for c in columns)
    return CheckConstraint(f"{total} = 1", name=name)


def _identifier(column: str) -> CheckConstraint:
    # Same rule as utils.ids.validate_identifier (GLOB character classes; no regex in SQLite).
    return CheckConstraint(
        f"length({column}) BETWEEN 1 AND 128 AND {column} NOT GLOB '*[^A-Za-z0-9._-]*' "
        f"AND {column} GLOB '[A-Za-z0-9]*' AND {column} NOT LIKE '%..%'",
        name=f"{column}_format",
    )


def _sha256(column: str) -> CheckConstraint:
    return CheckConstraint(
        f"length({column}) = 64 AND {column} NOT GLOB '*[^0-9a-f]*'", name=f"{column}_format"
    )


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: UTCDateTime(), dict[str, Any]: JSON, list[Any]: JSON}


class Scenario(Base):
    """Latest registered definition of a scenario (the exact definition used by a run is in RunConfiguration)."""

    __tablename__ = "scenarios"
    __table_args__ = (_identifier("scenario_id"),)

    scenario_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    configuration_version: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(Boolean)
    parameters: Mapped[dict[str, Any]]
    source_sha256: Mapped[str | None] = mapped_column(String(64))
    registered_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class Run(Base):
    """One execution attempt. A scientific run is one attempt of one repetition (revision 0002)."""

    __tablename__ = "runs"
    __table_args__ = (
        _identifier("run_id"),
        _in("status", RunStatus),
        _in("backend", BackendName),
        CheckConstraint("seed >= 0", name="seed_non_negative"),
        CheckConstraint("duration_s IS NULL OR duration_s >= 0", name="duration_non_negative"),
        CheckConstraint("manifest_sha256 IS NULL OR length(manifest_sha256) = 64", name="manifest_sha256_format"),
        _in("run_kind", RunKind),
        _in_or_null("attempt_reason", AttemptReason),
        _in_or_null("cleanup_status", CleanupStatus),
        _in_or_null("integrity_status", IntegrityStatus),
        CheckConstraint(
            "(run_kind = 'scientific') = (experiment_id IS NOT NULL AND configuration_id IS NOT NULL "
            "AND repetition_id IS NOT NULL AND attempt_number IS NOT NULL AND attempt_reason IS NOT NULL)",
            name="scientific_runs_belong_to_a_repetition",
        ),
        CheckConstraint(
            "run_kind = 'scientific' OR (experiment_id IS NULL AND configuration_id IS NULL AND repetition_id IS NULL "
            "AND attempt_number IS NULL AND attempt_reason IS NULL AND previous_run_id IS NULL)",
            name="non_scientific_runs_have_no_repetition",
        ),
        CheckConstraint("attempt_number IS NULL OR attempt_number >= 1", name="attempt_number_positive"),
        CheckConstraint(
            "attempt_reason IS NULL OR (attempt_reason = 'initial') = (previous_run_id IS NULL AND attempt_number = 1)",
            name="initial_attempt_consistency",
        ),
        CheckConstraint(
            "attempt_reason IS NOT 'manual_rerun' OR length(trim(coalesce(attempt_rationale, ''))) > 0",
            name="manual_rerun_requires_rationale",
        ),
        UniqueConstraint("repetition_id", "attempt_number"),
        Index(None, "scenario_id"),
        Index(None, "status"),
        Index(None, "created_at"),
        Index(None, "experiment_id"),
    )

    run_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    scenario_id: Mapped[str] = mapped_column(ForeignKey("scenarios.scenario_id", ondelete="RESTRICT"))
    seed: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    backend: Mapped[str] = mapped_column(String(16))
    run_directory: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    duration_s: Mapped[float | None] = mapped_column(Float)
    return_code: Mapped[int | None] = mapped_column(Integer)
    timed_out: Mapped[bool | None] = mapped_column(Boolean)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    manifest_sha256: Mapped[str | None] = mapped_column(String(64))
    # -- revision 0002 ---------------------------------------------------------------------
    run_kind: Mapped[str] = mapped_column(String(32), server_default=RunKind.AD_HOC.value)
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    configuration_id: Mapped[str | None] = mapped_column(ForeignKey("configurations.configuration_id", ondelete="RESTRICT"))
    repetition_id: Mapped[str | None] = mapped_column(ForeignKey("repetitions.repetition_id", ondelete="RESTRICT"))
    attempt_number: Mapped[int | None] = mapped_column(Integer)
    attempt_reason: Mapped[str | None] = mapped_column(String(16))
    previous_run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    attempt_rationale: Mapped[str | None] = mapped_column(Text)
    scenario_version_id: Mapped[str | None] = mapped_column(ForeignKey("scenario_versions.scenario_version_id", ondelete="RESTRICT"))
    cleanup_status: Mapped[str | None] = mapped_column(String(16))
    integrity_status: Mapped[str | None] = mapped_column(String(16))
    integrity_reasons: Mapped[list[Any] | None] = mapped_column(JSON)
    process_cleanup: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class RunConfiguration(Base):
    """The exact inputs of a run: scenario definition, effective parameters and command."""

    __tablename__ = "run_configurations"
    __table_args__ = (_sha256("config_effective_sha256"),)

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"), primary_key=True)
    scenario_definition: Mapped[dict[str, Any]]
    parameters: Mapped[dict[str, Any]]
    argv: Mapped[list[Any]]
    working_directory: Mapped[str] = mapped_column(Text)
    environment: Mapped[dict[str, Any]]
    timeout_s: Mapped[float] = mapped_column(Float)
    config_effective_sha256: Mapped[str] = mapped_column(String(64))


class EnvironmentSnapshot(Base):
    __tablename__ = "environment_snapshots"
    __table_args__ = (Index(None, "simulation_commit"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"), unique=True)
    platform: Mapped[dict[str, Any]]
    tool_versions: Mapped[dict[str, Any]]
    manager_git: Mapped[dict[str, Any]]
    simulation_git: Mapped[dict[str, Any]]
    manager_commit: Mapped[str | None] = mapped_column(String(64))
    simulation_commit: Mapped[str | None] = mapped_column(String(64))
    simulation_dirty: Mapped[bool | None] = mapped_column(Boolean)
    captured_at: Mapped[datetime]


class Artifact(Base):
    """Log and measurement artifact of a run; ``relative_path`` is relative to the run directory."""

    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("run_id", "relative_path"),
        _in("artifact_type", ArtifactType),
        _in("role", ArtifactRole),
        _sha256("sha256"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"))
    relative_path: Mapped[str] = mapped_column(Text)
    artifact_type: Mapped[str] = mapped_column(String(32))
    role: Mapped[str] = mapped_column(String(16))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    modified_at: Mapped[datetime]
    indexed_at: Mapped[datetime]


class Requirement(Base):
    __tablename__ = "requirements"
    __table_args__ = (_identifier("requirement_id"), _in("verification_method", VerificationMethod), _in("kind", RequirementKind))

    requirement_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    verification_method: Mapped[str] = mapped_column(String(16))
    acceptance_criterion: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(Text)
    # -- revision 0002 ---------------------------------------------------------------------
    kind: Mapped[str] = mapped_column(String(16), server_default=RequirementKind.SOFTWARE.value)
    version: Mapped[str] = mapped_column(String(32), server_default="1")


class VerificationTest(Base):
    __tablename__ = "verification_tests"
    __table_args__ = (_identifier("test_id"), _in("scope", VerificationScope), _in("method", VerificationMethod))

    test_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(String(32))
    method: Mapped[str] = mapped_column(String(16))
    procedure: Mapped[str] = mapped_column(Text)
    limitations: Mapped[str | None] = mapped_column(Text)


class RequirementTrace(Base):
    """Which verification test provides evidence for which requirement."""

    __tablename__ = "requirement_traces"

    requirement_id: Mapped[str] = mapped_column(
        ForeignKey("requirements.requirement_id", ondelete="CASCADE"), primary_key=True
    )
    test_id: Mapped[str] = mapped_column(ForeignKey("verification_tests.test_id", ondelete="CASCADE"), primary_key=True)


class VerificationResult(Base):
    """VerificationRecord: one execution of a verification case with its inputs, expectation and outcome."""

    __tablename__ = "verification_results"
    __table_args__ = (
        _in("outcome", VerificationOutcome),
        _in_or_null("verification_kind", VerificationKind),
        Index(None, "test_id", "evaluated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    test_id: Mapped[str] = mapped_column(ForeignKey("verification_tests.test_id", ondelete="RESTRICT"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    outcome: Mapped[str] = mapped_column(String(16))
    evaluated_at: Mapped[datetime]
    evidence: Mapped[list[Any]]
    notes: Mapped[str | None] = mapped_column(Text)
    limitations: Mapped[str | None] = mapped_column(Text)
    # -- revision 0002 ---------------------------------------------------------------------
    verification_kind: Mapped[str | None] = mapped_column(String(16))
    inputs: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    expected_result: Mapped[str | None] = mapped_column(Text)
    actual_result: Mapped[str | None] = mapped_column(Text)
    environment: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    software_versions: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    deviations: Mapped[str | None] = mapped_column(Text)


class MetricResult(Base):
    """A derived metric value. ``value`` is NULL when the metric is not valid for the window; missing data is never stored as 0."""

    __tablename__ = "metric_results"
    __table_args__ = (
        CheckConstraint("valid = 0 OR value IS NOT NULL", name="valid_requires_value"),
        CheckConstraint("n_samples >= 0 AND n_missing >= 0", name="counts_non_negative"),
        _in_or_null("validity", MetricValidity),
        CheckConstraint("validity IS NULL OR (validity = 'valid') = (valid = 1)", name="validity_matches_valid"),
        UniqueConstraint("run_id", "metric_id", "definition_version", "calculation_version", "entity_id"),
        Index(None, "run_id", "metric_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"))
    metric_id: Mapped[str] = mapped_column(String(128))
    definition_version: Mapped[str] = mapped_column(String(32))
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(32))
    valid: Mapped[bool] = mapped_column(Boolean)
    n_samples: Mapped[int] = mapped_column(Integer)
    n_missing: Mapped[int] = mapped_column(Integer)
    computed_at: Mapped[datetime]
    details: Mapped[dict[str, Any]]
    # -- revision 0002 ---------------------------------------------------------------------
    entity_id: Mapped[str | None] = mapped_column(String(128))  # e.g. "node[3]"; NULL = whole run
    validity: Mapped[str | None] = mapped_column(String(24))
    calculation_version: Mapped[str | None] = mapped_column(String(32))
    parameters: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class UncertaintyRecord(Base):
    __tablename__ = "uncertainty_records"
    __table_args__ = (
        _in("uncertainty_type", UncertaintyType),
        _in_or_null("scope", UncertaintyScope),
        _in_or_null("estimate_kind", EstimateKind),
        CheckConstraint("estimate_kind IS NOT 'quantitative' OR quantitative_estimate IS NOT NULL", name="quantitative_requires_value"),
        CheckConstraint("estimate_kind IS NOT 'qualitative' OR qualitative_description IS NOT NULL", name="qualitative_requires_description"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    scenario_id: Mapped[str | None] = mapped_column(ForeignKey("scenarios.scenario_id", ondelete="RESTRICT"))
    source: Mapped[str] = mapped_column(Text)
    uncertainty_type: Mapped[str] = mapped_column(String(16))
    characterization_method: Mapped[str] = mapped_column(Text)
    assumptions: Mapped[str | None] = mapped_column(Text)
    impact: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime]
    # -- revision 0002 ([M&S 28], [M&S 29], [M&S 33], 4.3.4) -------------------------------------
    record_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    metric_result_id: Mapped[int | None] = mapped_column(ForeignKey("metric_results.id", ondelete="RESTRICT"))
    scope: Mapped[str | None] = mapped_column(String(16))
    estimate_kind: Mapped[str | None] = mapped_column(String(16))
    quantitative_estimate: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    qualitative_description: Mapped[str | None] = mapped_column(Text)
    estimation_process: Mapped[str | None] = mapped_column(Text)
    limitations: Mapped[str | None] = mapped_column(Text)
    unexamined_factors: Mapped[str | None] = mapped_column(Text)


class Issue(Base):
    __tablename__ = "issues"
    __table_args__ = (
        _in("severity", IssueSeverity),
        _in("status", IssueStatus),
        CheckConstraint("(status = 'open') = (resolved_at IS NULL)", name="resolved_at_matches_status"),
        _in_or_null("issue_kind", IssueKind),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None]
    # -- revision 0002 ([M&S 51] defects through closure; [M&S 32] g waivers) ---------------
    issue_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    issue_kind: Mapped[str | None] = mapped_column(String(16))
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.requirement_id", ondelete="RESTRICT"))
    impact_assessment: Mapped[str | None] = mapped_column(Text)
    closure_rationale: Mapped[str | None] = mapped_column(Text)


class AssessmentRecord(Base):
    """Assessment narrative with evidence references; deliberately no score column."""

    __tablename__ = "assessment_records"
    __table_args__ = (
        _in("topic", AssessmentTopic),
        _in("review_status", ReviewStatus),
        _in_or_null("assessment_kind", AssessmentKind),
        _in_or_null("factor", AssessmentFactor),
        CheckConstraint(
            "(assessment_kind IS NULL AND factor IS NULL) "
            f"OR (assessment_kind = 'capability' AND factor IN ({', '.join(repr(f.value) for f in CAPABILITY_FACTORS)})) "
            f"OR (assessment_kind = 'results' AND factor IN ({', '.join(repr(f.value) for f in RESULTS_FACTORS)}))",
            name="factor_matches_kind",
        ),
        Index(None, "topic"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic: Mapped[str] = mapped_column(String(48))
    statement: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str | None] = mapped_column(Text)
    subject_run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    subject_scenario_id: Mapped[str | None] = mapped_column(ForeignKey("scenarios.scenario_id", ondelete="RESTRICT"))
    evidence: Mapped[list[Any]]
    assessor: Mapped[str] = mapped_column(Text)
    assessed_at: Mapped[datetime]
    review_status: Mapped[str] = mapped_column(String(16))
    # -- revision 0002 ([M&S 48], [M&S 31], [M&S 50], [M&S 35]) ---------------------------------
    record_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    assessment_kind: Mapped[str | None] = mapped_column(String(16))
    factor: Mapped[str | None] = mapped_column(String(48))
    assessed_level: Mapped[str | None] = mapped_column(Text)     # label on the project's declared scale; never combined across factors
    level_scale: Mapped[str | None] = mapped_column(Text)        # which labelling system the level uses (Appendix E.2)
    threshold_criterion_id: Mapped[int | None] = mapped_column(ForeignKey("acceptance_criteria.id", ondelete="RESTRICT"))
    gap_description: Mapped[str | None] = mapped_column(Text)


# =============================================================================================
# Revision 0002: experiment structure (EM-DOMAIN-001)
# =============================================================================================


class ScenarioVersion(Base):
    """Immutable snapshot of one scenario definition, identified by the hash of its content.

    ``content_sha256`` is the SHA-256 of the canonical JSON of the validated definition, so
    whitespace or comment changes in the file do not create a new version but any change of a
    value does. A declared ``configuration_version`` label may be used by one content only.
    """

    __tablename__ = "scenario_versions"
    __table_args__ = (
        _identifier("scenario_version_id"),
        _sha256("content_sha256"),
        UniqueConstraint("scenario_id", "content_sha256"),
        UniqueConstraint("scenario_id", "declared_version"),
    )

    scenario_version_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    scenario_id: Mapped[str] = mapped_column(ForeignKey("scenarios.scenario_id", ondelete="RESTRICT"))
    declared_version: Mapped[str] = mapped_column(String(64))
    content_sha256: Mapped[str] = mapped_column(String(64))
    definition: Mapped[dict[str, Any]]
    source_path: Mapped[str | None] = mapped_column(Text)
    source_sha256: Mapped[str | None] = mapped_column(String(64))
    source_revision: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # Git provenance of the file's repository
    created_at: Mapped[datetime]


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (_identifier("campaign_id"), _sha256("definition_sha256"))

    campaign_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    objective: Mapped[str | None] = mapped_column(Text)
    comparison_methodology: Mapped[str | None] = mapped_column(Text)
    definition_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]


class Experiment(Base):
    """A planned scientific investigation. Its definition is immutable once registered.

    A changed definition under the same ``experiment_id`` is refused: changed parameters make a
    new experiment. The use-related fields hold the records of NASA-STD-7009B [M&S 40]
    (intended use), [M&S 22] (proposed use), [M&S 25] (setup rationale) and [M&S 44]
    (information unique to the M&S needed for reporting); NULL means the record is missing.
    """

    __tablename__ = "experiments"
    __table_args__ = (
        _identifier("experiment_id"),
        _sha256("definition_sha256"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
    )

    experiment_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("campaigns.campaign_id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(Text)
    objective: Mapped[str] = mapped_column(Text)
    intended_use: Mapped[str | None] = mapped_column(Text)
    proposed_use: Mapped[str | None] = mapped_column(Text)
    setup_rationale: Mapped[str | None] = mapped_column(Text)
    reporting_information: Mapped[str | None] = mapped_column(Text)
    max_attempts: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict[str, Any]]
    definition_sha256: Mapped[str] = mapped_column(String(64))
    source_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime]


class ExperimentScenario(Base):
    """Which scenario versions an experiment uses (one experiment, several scenarios; one scenario, several experiments)."""

    __tablename__ = "experiment_scenarios"

    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"), primary_key=True)
    scenario_version_id: Mapped[str] = mapped_column(
        ForeignKey("scenario_versions.scenario_version_id", ondelete="RESTRICT"), primary_key=True
    )


class Configuration(Base):
    """One experimental configuration: a scenario version plus parameter values. Repetitions belong to it."""

    __tablename__ = "configurations"
    __table_args__ = (_identifier("configuration_id"), _sha256("parameters_sha256"))

    configuration_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    scenario_version_id: Mapped[str] = mapped_column(ForeignKey("scenario_versions.scenario_version_id", ondelete="RESTRICT"))
    description: Mapped[str | None] = mapped_column(Text)
    parameters: Mapped[dict[str, Any]]
    parameters_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]


class Repetition(Base):
    """A planned execution slot ``(configuration, index, seed)``; it exists before any run."""

    __tablename__ = "repetitions"
    __table_args__ = (
        _identifier("repetition_id"),
        UniqueConstraint("configuration_id", "repetition_index"),
        UniqueConstraint("configuration_id", "seed"),
        CheckConstraint("repetition_index >= 0", name="index_non_negative"),
        CheckConstraint("seed >= 0", name="seed_non_negative"),
    )

    repetition_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    configuration_id: Mapped[str] = mapped_column(ForeignKey("configurations.configuration_id", ondelete="RESTRICT"))
    repetition_index: Mapped[int] = mapped_column(Integer)
    seed: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime]


class ExecutionMessage(Base):
    """Warnings, errors and other notable messages of a run ([M&S 27]); ``explanation`` is added by a person."""

    __tablename__ = "execution_messages"
    __table_args__ = (
        _in("source", MessageSource),
        _in("severity", MessageSeverity),
        UniqueConstraint("run_id", "source", "origin", "line_number", "message"),
        Index(None, "run_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    source: Mapped[str] = mapped_column(String(24))
    severity: Mapped[str] = mapped_column(String(16))
    origin: Mapped[str] = mapped_column(Text)           # file relative to the run directory, or a manager component
    line_number: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime]


class SimulationRunManifest(Base):
    """The simulation's own ``run_manifest.json``, stored as read (never rewritten) with key provenance fields."""

    __tablename__ = "simulation_run_manifests"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"), primary_key=True)
    artifact_id: Mapped[int] = mapped_column(ForeignKey("artifacts.id", ondelete="RESTRICT"), unique=True)
    document: Mapped[dict[str, Any]]
    git_commit: Mapped[str | None] = mapped_column(String(64))
    git_dirty: Mapped[bool | None] = mapped_column(Boolean)
    toolchain: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    inputs_sha256: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    exit_status: Mapped[int | None] = mapped_column(Integer)
    repetition: Mapped[int | None] = mapped_column(Integer)
    recorded_at: Mapped[datetime]


# =============================================================================================
# Revision 0002: measurement ingestion (EM-COLLECTOR-001)
# =============================================================================================


class Ingestion(Base):
    """One parse of one immutable artifact by one parser version. Failed attempts are kept with their diagnostics."""

    __tablename__ = "ingestions"
    __table_args__ = (
        _in("status", IngestionStatus),
        _sha256("artifact_sha256"),
        Index("uq_ingestions_artifact_parser_success", "artifact_id", "parser", "parser_version", unique=True,
              sqlite_where=text("status != 'failed'")),
        Index(None, "run_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    artifact_id: Mapped[int] = mapped_column(ForeignKey("artifacts.id", ondelete="RESTRICT"))
    artifact_sha256: Mapped[str] = mapped_column(String(64))
    parser: Mapped[str] = mapped_column(String(64))
    parser_version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime]
    counts: Mapped[dict[str, Any]]
    file_header: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # OMNeT++ run attributes, itervars


class IngestionDiagnostic(Base):
    __tablename__ = "ingestion_diagnostics"
    __table_args__ = (_in("severity", DiagnosticSeverity), Index(None, "ingestion_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ingestion_id: Mapped[int] = mapped_column(ForeignKey("ingestions.id", ondelete="RESTRICT"))
    severity: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    line_number: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class SimulationParameter(Base):
    """``attr``/``itervar``/``config``/``par`` records of an OMNeT++ result file: the effective inputs of the run ([M&S 24])."""

    __tablename__ = "simulation_parameters"
    __table_args__ = (
        CheckConstraint("record_type IN ('attr', 'itervar', 'config', 'par')", name="record_type_valid"),
        UniqueConstraint("ingestion_id", "line_number"),
        Index(None, "ingestion_id", "name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ingestion_id: Mapped[int] = mapped_column(ForeignKey("ingestions.id", ondelete="RESTRICT"))
    record_type: Mapped[str] = mapped_column(String(8))
    module: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)        # exactly as written in the file
    unit: Mapped[str | None] = mapped_column(String(32))  # from a following 'attr unit' line, if any
    line_number: Mapped[int] = mapped_column(Integer)


class MeasurementSeries(Base):
    """One OMNeT++ vector or scalar as declared in the source file (identity: ingestion + source key)."""

    __tablename__ = "measurement_series"
    __table_args__ = (
        _in("kind", MeasurementKind),
        UniqueConstraint("ingestion_id", "source_key"),
        Index(None, "run_id", "name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ingestion_id: Mapped[int] = mapped_column(ForeignKey("ingestions.id", ondelete="RESTRICT"))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(8))
    source_key: Mapped[str] = mapped_column(String(64))   # vector id, or "scalar:<line>" for scalars
    module: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[str | None] = mapped_column(String(128))  # e.g. node[3]; NULL when the module names no entity
    column_spec: Mapped[str | None] = mapped_column(String(16))  # e.g. ETV
    unit: Mapped[str | None] = mapped_column(String(32))        # as declared in the source file; NULL = not declared
    documented_unit: Mapped[str | None] = mapped_column(String(32))  # from the measurement catalog, with its source
    unit_source: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict[str, Any]]
    declared_at_line: Mapped[int] = mapped_column(Integer)
    n_samples: Mapped[int] = mapped_column(Integer)
    quality_flags: Mapped[list[Any]]


class Measurement(Base):
    """One sample. ``raw_value`` is the exact text of the file; ``value`` is NULL if it is not a finite number."""

    __tablename__ = "measurements"
    __table_args__ = (
        _in("quality", SampleQuality),
        UniqueConstraint("series_id", "sample_index"),
        CheckConstraint("quality != 'ok' OR value IS NOT NULL", name="ok_requires_value"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("measurement_series.id", ondelete="RESTRICT"))
    sample_index: Mapped[int] = mapped_column(Integer)         # order of appearance in the file
    line_number: Mapped[int] = mapped_column(Integer)
    event_number: Mapped[int | None] = mapped_column(Integer)
    simulation_time_s: Mapped[float | None] = mapped_column(Float)  # OMNeT++ simulation time (s); never wall clock
    simulation_time_raw: Mapped[str | None] = mapped_column(String(48))
    value: Mapped[float | None] = mapped_column(Float)
    raw_value: Mapped[str] = mapped_column(String(64))
    quality: Mapped[str] = mapped_column(String(16))


# =============================================================================================
# Revision 0002: metrics (EM-METRICS-001)
# =============================================================================================


class MetricInput(Base):
    """Which measurement series a metric result was calculated from."""

    __tablename__ = "metric_inputs"

    metric_result_id: Mapped[int] = mapped_column(ForeignKey("metric_results.id", ondelete="RESTRICT"), primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("measurement_series.id", ondelete="RESTRICT"), primary_key=True)
    role: Mapped[str] = mapped_column(String(64))


class MetricAggregate(Base):
    """Descriptive statistics over the runs of one configuration; individual results stay untouched."""

    __tablename__ = "metric_aggregates"
    __table_args__ = (Index(None, "configuration_id", "metric_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    configuration_id: Mapped[str] = mapped_column(ForeignKey("configurations.configuration_id", ondelete="RESTRICT"))
    metric_id: Mapped[str] = mapped_column(String(128))
    definition_version: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(128))
    method: Mapped[str] = mapped_column(Text)
    statistics: Mapped[dict[str, Any]]
    n_runs: Mapped[int] = mapped_column(Integer)
    excluded: Mapped[list[Any]]  # runs/repetitions left out, each with its reason
    computed_at: Mapped[datetime]


class MetricAggregateMember(Base):
    __tablename__ = "metric_aggregate_members"

    aggregate_id: Mapped[int] = mapped_column(ForeignKey("metric_aggregates.id", ondelete="RESTRICT"), primary_key=True)
    metric_result_id: Mapped[int] = mapped_column(ForeignKey("metric_results.id", ondelete="RESTRICT"), primary_key=True)


# =============================================================================================
# Revision 0002: verification, validation and NASA-STD-7009B records (EM-VV-001)
# =============================================================================================


class EvidenceItem(Base):
    """An immutable reference to evidence: a file (with hash), an artifact of a run, or an external location."""

    __tablename__ = "evidence_items"
    __table_args__ = (
        _identifier("evidence_id"),
        _in("kind", EvidenceKind),
        CheckConstraint("sha256 IS NULL OR (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*')", name="sha256_format"),
    )

    evidence_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text)
    location: Mapped[str] = mapped_column(Text)  # path, URL or artifact reference
    sha256: Mapped[str | None] = mapped_column(String(64))
    artifact_id: Mapped[int | None] = mapped_column(ForeignKey("artifacts.id", ondelete="RESTRICT"))
    source_revision: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime]


class AcceptanceCriterion(Base):
    """An explicit, versioned acceptance criterion ([M&S 43]). Only approved criteria give pass/fail."""

    __tablename__ = "acceptance_criteria"
    __table_args__ = (
        _identifier("criterion_id"),
        UniqueConstraint("criterion_id", "version"),
        _in("category", CriterionCategory),
        _in_or_null("operator", ComparisonOperator),
        _in("approval_status", ApprovalStatus),
        CheckConstraint(
            "(metric_id IS NOT NULL AND operator IS NOT NULL AND threshold IS NOT NULL AND unit IS NOT NULL) "
            "OR (metric_id IS NULL AND method IS NOT NULL)",
            name="metric_or_method",
        ),
        CheckConstraint("approval_status != 'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)", name="approval_recorded"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    criterion_id: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(32))
    requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.requirement_id", ondelete="RESTRICT"))
    category: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text)
    metric_id: Mapped[str | None] = mapped_column(String(128))
    metric_definition_version: Mapped[str | None] = mapped_column(String(32))
    aggregation: Mapped[str | None] = mapped_column(String(32))  # how per-entity results are combined: "each" | "minimum" | "maximum"
    method: Mapped[str | None] = mapped_column(Text)
    operator: Mapped[str | None] = mapped_column(String(2))
    threshold: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(32))
    applicability: Mapped[dict[str, Any]]  # e.g. {"scenario_ids": [...], "entities": "followers"}
    source: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str | None] = mapped_column(Text)
    approval_status: Mapped[str] = mapped_column(String(16))
    approved_by: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime | None]
    recorded_at: Mapped[datetime]


class CriterionEvaluation(Base):
    """Result of comparing a run's metric results with one criterion version."""

    __tablename__ = "criterion_evaluations"
    __table_args__ = (
        _in("outcome", VerificationOutcome),
        CheckConstraint("outcome NOT IN ('fail', 'inconclusive') OR length(trim(coalesce(rationale, ''))) > 0",
                        name="negative_outcome_requires_rationale"),
        UniqueConstraint("criterion_pk", "run_id", "calculation_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    criterion_pk: Mapped[int] = mapped_column(ForeignKey("acceptance_criteria.id", ondelete="RESTRICT"))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    outcome: Mapped[str] = mapped_column(String(16))
    observed: Mapped[dict[str, Any]]   # per-entity values that were compared
    criterion_snapshot: Mapped[dict[str, Any]]
    rationale: Mapped[str | None] = mapped_column(Text)
    calculation_version: Mapped[str] = mapped_column(String(32))
    evaluated_at: Mapped[datetime]


class CriterionEvaluationInput(Base):
    __tablename__ = "criterion_evaluation_inputs"

    evaluation_id: Mapped[int] = mapped_column(ForeignKey("criterion_evaluations.id", ondelete="RESTRICT"), primary_key=True)
    metric_result_id: Mapped[int] = mapped_column(ForeignKey("metric_results.id", ondelete="RESTRICT"), primary_key=True)


class ValidationRecord(Base):
    """A validation activity ([M&S 17], [M&S 18]). Empirical validation requires referent evidence."""

    __tablename__ = "validation_records"
    __table_args__ = (
        _identifier("validation_id"),
        _in("kind", ValidationKind),
        _in("outcome", VerificationOutcome),
        CheckConstraint("kind != 'empirical' OR referent_evidence_id IS NOT NULL", name="empirical_requires_referent"),
    )

    validation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.requirement_id", ondelete="RESTRICT"))
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    scenario_version_id: Mapped[str | None] = mapped_column(ForeignKey("scenario_versions.scenario_version_id", ondelete="RESTRICT"))
    model_version: Mapped[str | None] = mapped_column(Text)  # e.g. simulation commit and dirty state
    intended_use: Mapped[str] = mapped_column(Text)
    referent_description: Mapped[str | None] = mapped_column(Text)
    referent_evidence_id: Mapped[str | None] = mapped_column(ForeignKey("evidence_items.evidence_id", ondelete="RESTRICT"))
    validation_domain: Mapped[str | None] = mapped_column(Text)
    conditions: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[list[Any]]
    comparison_method: Mapped[str | None] = mapped_column(Text)
    uncertainty: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(16))
    result_summary: Mapped[str | None] = mapped_column(Text)
    limitations: Mapped[str | None] = mapped_column(Text)
    assessor: Mapped[str] = mapped_column(Text)
    recorded_at: Mapped[datetime]


class SensitivityStudy(Base):
    """Extent and results of a sensitivity analysis ([M&S 30])."""

    __tablename__ = "sensitivity_studies"
    __table_args__ = (_identifier("study_id"),)

    study_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    method: Mapped[str] = mapped_column(Text)
    parameters_varied: Mapped[list[Any]]
    parameter_ranges: Mapped[dict[str, Any]]
    extent: Mapped[str] = mapped_column(Text)
    results: Mapped[str | None] = mapped_column(Text)
    unexamined_factors: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime]


class TechnicalReview(Base):
    """A technical review ([M&S 9], reported per [M&S 36]). Participants are recorded by role and pseudonym."""

    __tablename__ = "technical_reviews"
    __table_args__ = (_identifier("review_id"), _in("phase", ReviewPhase))

    review_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    phase: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(Text)
    review_date: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD
    participants: Mapped[list[Any]]
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime]


class ReviewFinding(Base):
    __tablename__ = "review_findings"
    __table_args__ = (
        _in("status", FindingStatus),
        UniqueConstraint("review_id", "finding_key"),
        CheckConstraint("(status = 'closed') = (closed_at IS NOT NULL)", name="closed_at_matches_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    review_id: Mapped[str] = mapped_column(ForeignKey("technical_reviews.review_id", ondelete="RESTRICT"))
    finding_key: Mapped[str] = mapped_column(String(64))
    finding: Mapped[str] = mapped_column(Text)
    recommendation: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    closed_at: Mapped[datetime | None]


class PersonnelQualification(Base):
    """[M&S 37]: education, training and experience by role. ``person_ref`` is a pseudonym, not a name."""

    __tablename__ = "personnel_qualifications"
    __table_args__ = (_identifier("qualification_id"), _in("role", PersonnelRole))

    qualification_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    person_ref: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16))
    education: Mapped[str | None] = mapped_column(Text)
    training: Mapped[str | None] = mapped_column(Text)
    experience: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime]


class ExperimentPersonnel(Base):
    __tablename__ = "experiment_personnel"

    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"), primary_key=True)
    qualification_id: Mapped[str] = mapped_column(
        ForeignKey("personnel_qualifications.qualification_id", ondelete="RESTRICT"), primary_key=True
    )


class RiskRecord(Base):
    """[M&S 49] assessed risk, and [M&S 39] the acceptance decision with its rationale."""

    __tablename__ = "risk_records"
    __table_args__ = (
        _identifier("risk_id"),
        _in("topic", RiskTopic),
        _in("decision", RiskDecision),
        CheckConstraint(
            "decision = 'pending' OR (length(trim(coalesce(decision_rationale, ''))) > 0 AND decision_owner IS NOT NULL "
            "AND decided_at IS NOT NULL)",
            name="decision_requires_rationale_and_owner",
        ),
    )

    risk_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    topic: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    likelihood: Mapped[str | None] = mapped_column(Text)  # on the scale the project defines; NULL when not defined
    likelihood_scale: Mapped[str | None] = mapped_column(Text)
    consequence: Mapped[str | None] = mapped_column(Text)
    impact: Mapped[str | None] = mapped_column(Text)
    mitigation: Mapped[str | None] = mapped_column(Text)
    residual_risk: Mapped[str | None] = mapped_column(Text)
    decision: Mapped[str] = mapped_column(String(16))
    decision_rationale: Mapped[str | None] = mapped_column(Text)
    decision_owner: Mapped[str | None] = mapped_column(Text)  # a role, not a person's name
    decided_at: Mapped[datetime | None]
    recorded_at: Mapped[datetime]


class Caveat(Base):
    """An explicit warning that must accompany reported results ([M&S 32] a-h)."""

    __tablename__ = "caveats"
    __table_args__ = (
        _in("category", CaveatCategory),
        _in("impact_status", ImpactStatus),
        CheckConstraint("impact_status != 'assessed' OR length(trim(coalesce(impact_estimate, ''))) > 0", name="assessed_requires_estimate"),
        CheckConstraint("experiment_id IS NOT NULL OR run_id IS NOT NULL", name="has_subject"),
        UniqueConstraint("caveat_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    caveat_key: Mapped[str] = mapped_column(String(160))  # deterministic, so automatic recording is idempotent
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)
    impact_status: Mapped[str] = mapped_column(String(16))
    impact_estimate: Mapped[str | None] = mapped_column(Text)
    criterion_evaluation_id: Mapped[int | None] = mapped_column(ForeignKey("criterion_evaluations.id", ondelete="RESTRICT"))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="RESTRICT"))
    execution_message_id: Mapped[int | None] = mapped_column(ForeignKey("execution_messages.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime]


class MSRecordEntry(Base):
    """Appendix A (Requirements Identification Matrix): applicability and persistent location of each record."""

    __tablename__ = "ms_record_registry"
    __table_args__ = (
        _in("applicable", Applicability),
        CheckConstraint("applicable != 'no' OR length(trim(coalesce(rationale, ''))) > 0", name="not_applicable_requires_rationale"),
    )

    ms_requirement: Mapped[str] = mapped_column(String(16), primary_key=True)  # e.g. "M&S 32"
    section: Mapped[str] = mapped_column(String(16))
    applicable: Mapped[str] = mapped_column(String(16))
    location: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime]


class EvidenceLink(Base):
    """Links one evidence item to exactly one subject, keeping a real foreign key for each subject type."""

    __tablename__ = "evidence_links"
    __table_args__ = (
        _exactly_one("exactly_one_subject", "requirement_id", "experiment_id", "run_id", "scenario_version_id",
                     "verification_result_id", "validation_id", "assessment_record_id", "risk_id", "review_id",
                     "metric_result_id", "issue_id", "criterion_evaluation_id"),
        Index(None, "evidence_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence_items.evidence_id", ondelete="RESTRICT"))
    relation: Mapped[str] = mapped_column(String(32), server_default="supports")
    requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.requirement_id", ondelete="RESTRICT"))
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    scenario_version_id: Mapped[str | None] = mapped_column(ForeignKey("scenario_versions.scenario_version_id", ondelete="RESTRICT"))
    verification_result_id: Mapped[int | None] = mapped_column(ForeignKey("verification_results.id", ondelete="RESTRICT"))
    validation_id: Mapped[str | None] = mapped_column(ForeignKey("validation_records.validation_id", ondelete="RESTRICT"))
    assessment_record_id: Mapped[int | None] = mapped_column(ForeignKey("assessment_records.id", ondelete="RESTRICT"))
    risk_id: Mapped[str | None] = mapped_column(ForeignKey("risk_records.risk_id", ondelete="RESTRICT"))
    review_id: Mapped[str | None] = mapped_column(ForeignKey("technical_reviews.review_id", ondelete="RESTRICT"))
    metric_result_id: Mapped[int | None] = mapped_column(ForeignKey("metric_results.id", ondelete="RESTRICT"))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="RESTRICT"))
    criterion_evaluation_id: Mapped[int | None] = mapped_column(ForeignKey("criterion_evaluations.id", ondelete="RESTRICT"))


class RequirementLink(Base):
    """Traceability between requirements (project -> model -> scenario) and from requirements to criteria/experiments."""

    __tablename__ = "requirement_links"
    __table_args__ = (
        _exactly_one("exactly_one_target", "parent_requirement_id", "experiment_id", "scenario_id"),
        CheckConstraint("relation IN ('refines', 'derives_from', 'evaluated_by')", name="relation_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requirement_id: Mapped[str] = mapped_column(ForeignKey("requirements.requirement_id", ondelete="RESTRICT"))
    relation: Mapped[str] = mapped_column(String(16))
    parent_requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.requirement_id", ondelete="RESTRICT"))
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.experiment_id", ondelete="RESTRICT"))
    scenario_id: Mapped[str | None] = mapped_column(ForeignKey("scenarios.scenario_id", ondelete="RESTRICT"))


# Append-only evidence: the migration creates BEFORE UPDATE / BEFORE DELETE triggers for these tables.
IMMUTABLE_TABLES: tuple[str, ...] = (
    "campaigns",
    "experiments",
    "experiment_scenarios",
    "configurations",
    "repetitions",
    "scenario_versions",
    "artifacts",
    "ingestions",
    "ingestion_diagnostics",
    "simulation_parameters",
    "measurement_series",
    "measurements",
    "metric_inputs",
    "metric_aggregate_members",
    "simulation_run_manifests",
    "evidence_items",
    "criterion_evaluations",
    "criterion_evaluation_inputs",
    "metric_results",
    "metric_aggregates",
)
# acceptance_criteria: a version may only change its approval state (trigger); a changed
# criterion is a new version.
