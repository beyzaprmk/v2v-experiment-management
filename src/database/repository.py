"""Controlled data access. Callers pass ready-made rows; this layer contains no simulation logic."""

from collections.abc import Sequence
from datetime import datetime

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from database import models as m
from domain.enums import TERMINAL_STATUSES, CleanupStatus, IntegrityStatus, RunStatus
from errors import DatabaseError


class ExperimentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # -- scenarios and runs ------------------------------------------------------------------

    def upsert_scenario(self, scenario: m.Scenario) -> m.Scenario:
        existing = self.session.get(m.Scenario, scenario.scenario_id)
        if existing is None:
            self.session.add(scenario)
            return scenario
        for column in ("name", "description", "configuration_version", "enabled", "parameters", "source_sha256", "updated_at"):
            setattr(existing, column, getattr(scenario, column))
        return existing

    def register_scenario_version(self, version: m.ScenarioVersion) -> m.ScenarioVersion:
        """Store an immutable scenario version; return the existing row if this content is already known.

        A declared version label that already belongs to different content is refused: the label
        would otherwise silently stand for two different definitions.
        """
        existing = self.session.get(m.ScenarioVersion, version.scenario_version_id)
        if existing is not None:
            if existing.content_sha256 != version.content_sha256:
                raise DatabaseError(f"scenario version id collision for {version.scenario_version_id}")
            return existing
        clash = self.session.scalar(
            select(m.ScenarioVersion).where(
                m.ScenarioVersion.scenario_id == version.scenario_id,
                m.ScenarioVersion.declared_version == version.declared_version,
            )
        )
        if clash is not None:
            raise DatabaseError(
                f"scenario {version.scenario_id} configuration_version {version.declared_version!r} is already registered "
                f"with different content ({clash.scenario_version_id}); declare a new configuration_version"
            )
        self.session.add(version)
        self.session.flush()
        return version

    def get_scenario_version(self, scenario_version_id: str) -> m.ScenarioVersion | None:
        return self.session.get(m.ScenarioVersion, scenario_version_id)

    def scenario_versions(self, scenario_id: str) -> list[m.ScenarioVersion]:
        return list(self.session.scalars(
            select(m.ScenarioVersion).where(m.ScenarioVersion.scenario_id == scenario_id).order_by(m.ScenarioVersion.created_at)
        ))

    def add_run(self, run: m.Run, configuration: m.RunConfiguration, environment: m.EnvironmentSnapshot) -> None:
        if self.session.get(m.Run, run.run_id) is not None:
            raise DatabaseError(f"run {run.run_id} is already registered")
        self.session.add(run)
        self.session.flush()  # parent row first, so FK violations surface here
        self.session.add_all([configuration, environment])

    def finish_run(
        self,
        run_id: str,
        *,
        status: RunStatus,
        started_at: datetime | None,
        ended_at: datetime | None,
        duration_s: float | None,
        return_code: int | None,
        timed_out: bool | None,
        failure_reason: str | None,
        manifest_sha256: str | None,
        artifacts: Sequence[m.Artifact],
        cleanup_status: CleanupStatus | None = None,
        process_cleanup: dict[str, Any] | None = None,
        integrity_status: IntegrityStatus | None = None,
        integrity_reasons: list[str] | None = None,
    ) -> m.Run:
        """Record the terminal state of a run. A finished run cannot be finished again."""
        run = self.session.get(m.Run, run_id)
        if run is None:
            raise DatabaseError(f"run {run_id} is not registered")
        if run.status in TERMINAL_STATUSES:
            raise DatabaseError(f"run {run_id} already has terminal status {run.status!r}")
        if status not in TERMINAL_STATUSES:
            raise DatabaseError(f"{status!r} is not a terminal status")
        run.status = status
        run.started_at, run.ended_at, run.duration_s = started_at, ended_at, duration_s
        run.return_code, run.timed_out, run.failure_reason = return_code, timed_out, failure_reason
        run.manifest_sha256 = manifest_sha256
        run.cleanup_status = cleanup_status.value if cleanup_status else None
        run.process_cleanup = process_cleanup
        run.integrity_status = integrity_status.value if integrity_status else None
        run.integrity_reasons = integrity_reasons
        self.session.add_all(artifacts)
        return run

    def add_execution_messages(self, messages: Sequence[m.ExecutionMessage]) -> int:
        """Add messages that are not yet recorded (same run, source, origin, line and text); return how many were new."""
        added = 0
        for message in messages:
            exists = self.session.scalar(select(func.count()).select_from(m.ExecutionMessage).where(
                m.ExecutionMessage.run_id == message.run_id, m.ExecutionMessage.source == message.source,
                m.ExecutionMessage.origin == message.origin, m.ExecutionMessage.message == message.message,
                (m.ExecutionMessage.line_number == message.line_number) if message.line_number is not None
                else m.ExecutionMessage.line_number.is_(None),
            ))
            if not exists:
                self.session.add(message)
                added += 1
        return added

    def execution_messages(self, run_id: str) -> list[m.ExecutionMessage]:
        return list(self.session.scalars(select(m.ExecutionMessage).where(m.ExecutionMessage.run_id == run_id).order_by(m.ExecutionMessage.id)))

    def get_run(self, run_id: str) -> m.Run | None:
        return self.session.get(m.Run, run_id)

    def list_runs(self, scenario_id: str | None = None) -> list[m.Run]:
        query = select(m.Run).order_by(m.Run.created_at)
        if scenario_id is not None:
            query = query.where(m.Run.scenario_id == scenario_id)
        return list(self.session.scalars(query))

    def artifacts_for_run(self, run_id: str) -> list[m.Artifact]:
        return list(self.session.scalars(select(m.Artifact).where(m.Artifact.run_id == run_id).order_by(m.Artifact.relative_path)))

    def get_run_configuration(self, run_id: str) -> m.RunConfiguration | None:
        return self.session.get(m.RunConfiguration, run_id)

    def get_environment_snapshot(self, run_id: str) -> m.EnvironmentSnapshot | None:
        return self.session.scalar(select(m.EnvironmentSnapshot).where(m.EnvironmentSnapshot.run_id == run_id))

    def add_simulation_run_manifest(self, manifest: m.SimulationRunManifest) -> None:
        self.session.add(manifest)

    def get_simulation_run_manifest(self, run_id: str) -> m.SimulationRunManifest | None:
        return self.session.get(m.SimulationRunManifest, run_id)

    # -- metrics -----------------------------------------------------------------------------

    def add_metric_result(self, result: m.MetricResult) -> None:
        self.session.add(result)

    def metric_results_for_run(self, run_id: str) -> list[m.MetricResult]:
        return list(
            self.session.scalars(
                select(m.MetricResult).where(m.MetricResult.run_id == run_id).order_by(m.MetricResult.metric_id)
            )
        )

    def list_metric_results(self, metric_id: str | None = None) -> list[m.MetricResult]:
        query = select(m.MetricResult).order_by(m.MetricResult.computed_at)
        if metric_id is not None:
            query = query.where(m.MetricResult.metric_id == metric_id)
        return list(self.session.scalars(query))

    # -- verification ------------------------------------------------------------------------

    def upsert_requirement(self, requirement: m.Requirement) -> None:
        self.session.merge(requirement)

    def upsert_verification_test(self, test: m.VerificationTest, requirement_ids: Sequence[str]) -> None:
        self.session.merge(test)
        self.session.flush()
        self.session.execute(delete(m.RequirementTrace).where(m.RequirementTrace.test_id == test.test_id))
        self.session.add_all(m.RequirementTrace(requirement_id=r, test_id=test.test_id) for r in requirement_ids)

    def add_verification_result(self, result: m.VerificationResult) -> None:
        self.session.add(result)

    def requirements(self) -> list[m.Requirement]:
        return list(self.session.scalars(select(m.Requirement).order_by(m.Requirement.requirement_id)))

    def verification_tests(self) -> list[m.VerificationTest]:
        return list(self.session.scalars(select(m.VerificationTest).order_by(m.VerificationTest.test_id)))

    def traces(self) -> list[m.RequirementTrace]:
        return list(self.session.scalars(select(m.RequirementTrace)))

    def verification_results(self) -> list[m.VerificationResult]:
        return list(self.session.scalars(select(m.VerificationResult).order_by(m.VerificationResult.evaluated_at)))

    def verification_results_for_run(self, run_id: str) -> list[m.VerificationResult]:
        return list(
            self.session.scalars(
                select(m.VerificationResult)
                .where(m.VerificationResult.run_id == run_id)
                .order_by(m.VerificationResult.evaluated_at)
            )
        )

    # -- assessment, uncertainty & issues ----------------------------------------------------

    def add_assessment_record(self, record: m.AssessmentRecord) -> None:
        self.session.add(record)

    def assessment_records(self, run_id: str | None = None) -> list[m.AssessmentRecord]:
        query = select(m.AssessmentRecord).order_by(m.AssessmentRecord.assessed_at)
        if run_id is not None:
            query = query.where(m.AssessmentRecord.subject_run_id == run_id)
        return list(self.session.scalars(query))

    def add_uncertainty_record(self, record: m.UncertaintyRecord) -> None:
        self.session.add(record)

    def uncertainty_records(self, run_id: str | None = None) -> list[m.UncertaintyRecord]:
        query = select(m.UncertaintyRecord).order_by(m.UncertaintyRecord.recorded_at)
        if run_id is not None:
            query = query.where(m.UncertaintyRecord.run_id == run_id)
        return list(self.session.scalars(query))

    def add_issue(self, issue: m.Issue) -> None:
        self.session.add(issue)

    def issues(self, run_id: str | None = None) -> list[m.Issue]:
        query = select(m.Issue).order_by(m.Issue.created_at)
        if run_id is not None:
            query = query.where(m.Issue.run_id == run_id)
        return list(self.session.scalars(query))
