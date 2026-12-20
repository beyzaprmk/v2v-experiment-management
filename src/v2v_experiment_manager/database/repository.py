"""Controlled data access. Callers pass ready-made rows; this layer contains no simulation logic."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from v2v_experiment_manager.database import models as m
from v2v_experiment_manager.domain.enums import TERMINAL_STATUSES, RunStatus
from v2v_experiment_manager.errors import DatabaseError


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
        self.session.add_all(artifacts)
        return run

    def get_run(self, run_id: str) -> m.Run | None:
        return self.session.get(m.Run, run_id)

    def list_runs(self, scenario_id: str | None = None) -> list[m.Run]:
        query = select(m.Run).order_by(m.Run.created_at)
        if scenario_id is not None:
            query = query.where(m.Run.scenario_id == scenario_id)
        return list(self.session.scalars(query))

    def artifacts_for_run(self, run_id: str) -> list[m.Artifact]:
        return list(self.session.scalars(select(m.Artifact).where(m.Artifact.run_id == run_id).order_by(m.Artifact.relative_path)))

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

    # -- assessment --------------------------------------------------------------------------

    def add_assessment_record(self, record: m.AssessmentRecord) -> None:
        self.session.add(record)

    def add_uncertainty_record(self, record: m.UncertaintyRecord) -> None:
        self.session.add(record)
