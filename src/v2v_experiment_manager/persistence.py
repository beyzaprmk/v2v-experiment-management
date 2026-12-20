"""Mapping between validated domain/manifest models and database rows.

Lives outside ``database`` so the database layer does not depend on manifest, verification
or assessment modules.
"""

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from v2v_experiment_manager.artifacts.index import ArtifactRecord
from v2v_experiment_manager.assessment.models import AssessmentRecord, UncertaintyRecord
from v2v_experiment_manager.database import models as m
from v2v_experiment_manager.domain.enums import MessageSeverity, MessageSource
from v2v_experiment_manager.domain.fields import thaw
from v2v_experiment_manager.manifest.models import RunManifest
from v2v_experiment_manager.scenario.loader import LoadedScenario
from v2v_experiment_manager.verification.models import Requirement, VerificationResult, VerificationTest


def scenario_row(loaded: LoadedScenario, now: datetime) -> m.Scenario:
    s = loaded.scenario
    return m.Scenario(
        scenario_id=s.scenario_id,
        name=s.name,
        description=s.description,
        configuration_version=s.configuration_version,
        enabled=s.enabled,
        parameters=thaw(s.parameters),
        source_sha256=loaded.source_sha256,
        registered_at=now,
        updated_at=now,
    )


def scenario_version_row(loaded: LoadedScenario, now: datetime, source_revision: dict | None = None) -> m.ScenarioVersion:
    s = loaded.scenario
    return m.ScenarioVersion(
        scenario_version_id=loaded.version_id,
        scenario_id=s.scenario_id,
        declared_version=s.configuration_version,
        content_sha256=loaded.content_sha256,
        definition=s.model_dump(mode="json"),
        source_path=str(loaded.source_path) if loaded.source_path else None,
        source_sha256=loaded.source_sha256,
        source_revision=source_revision,
        created_at=now,
    )


def manager_message_rows(
    run_id: str, messages: Iterable[tuple[MessageSeverity, str, str]], now: datetime
) -> list[m.ExecutionMessage]:
    return [
        m.ExecutionMessage(run_id=run_id, source=MessageSource.MANAGER.value, severity=severity.value,
                           origin=origin, line_number=None, message=text, recorded_at=now)
        for severity, origin, text in messages
    ]


def run_rows(manifest: RunManifest, run_directory: Path) -> tuple[m.Run, m.RunConfiguration, m.EnvironmentSnapshot]:
    request = manifest.request
    attempt = manifest.attempt
    run = m.Run(
        run_id=manifest.run_id,
        scenario_id=manifest.scenario_id,
        seed=manifest.seed,
        status=manifest.status.value,
        backend=manifest.backend.name.value,
        run_directory=str(run_directory),
        created_at=manifest.created_at,
        run_kind=attempt.run_kind.value,
        experiment_id=attempt.experiment_id,
        configuration_id=attempt.configuration_id,
        repetition_id=attempt.repetition_id,
        attempt_number=attempt.attempt_number,
        attempt_reason=attempt.attempt_reason.value if attempt.attempt_reason else None,
        previous_run_id=attempt.previous_run_id,
        attempt_rationale=attempt.rationale,
        scenario_version_id=manifest.scenario.version_id,
    )
    configuration = m.RunConfiguration(
        run_id=manifest.run_id,
        scenario_definition=manifest.scenario.model_dump(mode="json"),
        parameters=thaw(request.parameters),
        argv=list(request.argv),
        working_directory=str(request.working_directory),
        environment=dict(request.environment),
        timeout_s=request.timeout_s,
        config_effective_sha256=manifest.configuration.effective_sha256,
    )
    provenance = manifest.provenance
    environment = m.EnvironmentSnapshot(
        run_id=manifest.run_id,
        platform=manifest.environment.platform.model_dump(mode="json"),
        tool_versions={k: v.model_dump(mode="json") for k, v in manifest.environment.tool_versions.items()},
        manager_git=provenance.manager.model_dump(mode="json"),
        simulation_git=provenance.simulation.model_dump(mode="json"),
        manager_commit=provenance.manager.commit,
        simulation_commit=provenance.simulation.commit,
        simulation_dirty=provenance.simulation.dirty,
        captured_at=manifest.created_at,
    )
    return run, configuration, environment


def artifact_rows(records: tuple[ArtifactRecord, ...]) -> list[m.Artifact]:
    return [
        m.Artifact(
            run_id=r.run_id,
            relative_path=r.relative_path,
            artifact_type=r.artifact_type.value,
            role=r.role.value,
            size_bytes=r.size_bytes,
            sha256=r.sha256,
            modified_at=r.modified_at,
            indexed_at=r.indexed_at,
        )
        for r in records
    ]


def requirement_row(r: Requirement) -> m.Requirement:
    return m.Requirement(
        requirement_id=r.requirement_id,
        title=r.title,
        description=r.description,
        verification_method=r.verification_method.value,
        acceptance_criterion=r.acceptance_criterion,
        source=r.source,
    )


def verification_test_row(t: VerificationTest) -> m.VerificationTest:
    return m.VerificationTest(
        test_id=t.test_id, title=t.title, scope=t.scope.value, method=t.method.value,
        procedure=t.procedure, limitations=t.limitations,
    )


def verification_result_row(r: VerificationResult) -> m.VerificationResult:
    return m.VerificationResult(
        test_id=r.test_id, run_id=r.run_id, outcome=r.outcome.value, evaluated_at=r.evaluated_at,
        evidence=[e.model_dump(mode="json") for e in r.evidence], notes=r.notes, limitations=r.limitations,
    )


def verification_result_from_row(row: m.VerificationResult) -> VerificationResult:
    return VerificationResult.model_validate(
        {
            "test_id": row.test_id, "outcome": row.outcome, "evaluated_at": row.evaluated_at,
            "run_id": row.run_id, "evidence": row.evidence, "notes": row.notes, "limitations": row.limitations,
        }
    )


def assessment_row(r: AssessmentRecord) -> m.AssessmentRecord:
    return m.AssessmentRecord(
        topic=r.topic.value, statement=r.statement, rationale=r.rationale, subject_run_id=r.subject_run_id,
        subject_scenario_id=r.subject_scenario_id, evidence=[e.model_dump(mode="json") for e in r.evidence],
        assessor=r.assessor, assessed_at=r.assessed_at, review_status=r.review_status.value,
    )


def uncertainty_row(r: UncertaintyRecord) -> m.UncertaintyRecord:
    return m.UncertaintyRecord(
        run_id=r.run_id, scenario_id=r.scenario_id, source=r.source, uncertainty_type=r.uncertainty_type.value,
        characterization_method=r.characterization_method, assumptions=r.assumptions, impact=r.impact,
        recorded_at=r.recorded_at,
    )
