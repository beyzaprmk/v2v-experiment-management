"""SQLAlchemy models (schema revision 0001, see ``db/migrations/versions``).

Design rules:

* SQLite stores metadata and relationships only; high-volume measurements stay in run files
  and are referenced through ``artifacts``.
* Wall-clock timestamps are stored as fixed-width ISO 8601 UTC text
  (``YYYY-MM-DDTHH:MM:SS.ffffffZ``), so they sort correctly as text. Simulation time is never
  stored in these columns.
* Allowed status values are enforced with named CHECK constraints derived from the shared
  domain enums.
* JSON columns hold structured, already validated documents (parameters, evidence lists).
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
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from v2v_experiment_manager.domain.enums import (
    ArtifactRole,
    ArtifactType,
    AssessmentTopic,
    BackendName,
    IssueSeverity,
    IssueStatus,
    ReviewStatus,
    RunStatus,
    UncertaintyType,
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
    __tablename__ = "runs"
    __table_args__ = (
        _identifier("run_id"),
        _in("status", RunStatus),
        _in("backend", BackendName),
        CheckConstraint("seed >= 0", name="seed_non_negative"),
        CheckConstraint("duration_s IS NULL OR duration_s >= 0", name="duration_non_negative"),
        CheckConstraint("manifest_sha256 IS NULL OR length(manifest_sha256) = 64", name="manifest_sha256_format"),
        Index(None, "scenario_id"),
        Index(None, "status"),
        Index(None, "created_at"),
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
    __table_args__ = (_identifier("requirement_id"), _in("verification_method", VerificationMethod))

    requirement_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    verification_method: Mapped[str] = mapped_column(String(16))
    acceptance_criterion: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(Text)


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
    __tablename__ = "verification_results"
    __table_args__ = (_in("outcome", VerificationOutcome), Index(None, "test_id", "evaluated_at"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    test_id: Mapped[str] = mapped_column(ForeignKey("verification_tests.test_id", ondelete="RESTRICT"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    outcome: Mapped[str] = mapped_column(String(16))
    evaluated_at: Mapped[datetime]
    evidence: Mapped[list[Any]]
    notes: Mapped[str | None] = mapped_column(Text)
    limitations: Mapped[str | None] = mapped_column(Text)


class MetricResult(Base):
    """A derived metric value. ``value`` is NULL when the metric is not valid for the window; missing data is never stored as 0."""

    __tablename__ = "metric_results"
    __table_args__ = (
        CheckConstraint("valid = 0 OR value IS NOT NULL", name="valid_requires_value"),
        CheckConstraint("n_samples >= 0 AND n_missing >= 0", name="counts_non_negative"),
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


class UncertaintyRecord(Base):
    __tablename__ = "uncertainty_records"
    __table_args__ = (_in("uncertainty_type", UncertaintyType),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    scenario_id: Mapped[str | None] = mapped_column(ForeignKey("scenarios.scenario_id", ondelete="RESTRICT"))
    source: Mapped[str] = mapped_column(Text)
    uncertainty_type: Mapped[str] = mapped_column(String(16))
    characterization_method: Mapped[str] = mapped_column(Text)
    assumptions: Mapped[str | None] = mapped_column(Text)
    impact: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime]


class Issue(Base):
    __tablename__ = "issues"
    __table_args__ = (
        _in("severity", IssueSeverity),
        _in("status", IssueStatus),
        CheckConstraint("(status = 'open') = (resolved_at IS NULL)", name="resolved_at_matches_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None]


class AssessmentRecord(Base):
    """Assessment narrative with evidence references; deliberately no score column."""

    __tablename__ = "assessment_records"
    __table_args__ = (_in("topic", AssessmentTopic), _in("review_status", ReviewStatus), Index(None, "topic"))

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
