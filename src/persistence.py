"""Mapping between validated domain/manifest models and database rows.

Lives outside ``database`` so the database layer does not depend on manifest, verification
or assessment modules.
"""

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from artifacts.index import ArtifactRecord
from assessment.models import AssessmentRecord, UncertaintyRecord
from database import models as m
from domain.enums import MessageSeverity, MessageSource, MetricValidity
from domain.fields import thaw
from manifest.models import RunManifest
from metrics.definitions import MetricRecord
from scenario.loader import LoadedScenario
from verification.models import Requirement, VerificationResult, VerificationTest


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
    inputs: dict[str, Any] = {}
    if r.requirement_id is not None:
        inputs["requirement_id"] = r.requirement_id
    if r.scenario_id is not None:
        inputs["scenario_id"] = r.scenario_id
    if r.acceptance_criterion is not None:
        inputs["acceptance_criterion"] = r.acceptance_criterion
    return m.VerificationResult(
        test_id=r.test_id,
        run_id=r.run_id,
        outcome=r.outcome.value,
        evaluated_at=r.evaluated_at,
        evidence=[e.model_dump(mode="json") for e in r.evidence],
        notes=r.notes,
        limitations=r.limitations,
        inputs=inputs or None,
        expected_result=r.expected_result,
        actual_result=r.actual_result,
    )


def verification_result_from_row(row: m.VerificationResult) -> VerificationResult:
    inputs = row.inputs or {}
    return VerificationResult.model_validate(
        {
            "test_id": row.test_id,
            "outcome": row.outcome,
            "evaluated_at": row.evaluated_at,
            "run_id": row.run_id,
            "requirement_id": inputs.get("requirement_id"),
            "scenario_id": inputs.get("scenario_id"),
            "expected_result": row.expected_result,
            "actual_result": row.actual_result,
            "acceptance_criterion": inputs.get("acceptance_criterion"),
            "evidence": row.evidence,
            "notes": row.notes,
            "limitations": row.limitations,
        }
    )


def metric_result_row(record: MetricRecord) -> m.MetricResult:
    details = dict(record.details)
    details["scenario_id"] = record.scenario_id
    details["calculation_method"] = record.calculation_method
    if record.source_artifact is not None:
        details["source_artifact"] = record.source_artifact
    return m.MetricResult(
        run_id=record.run_id,
        metric_id=record.metric_id,
        definition_version=record.definition_version,
        value=record.value,
        unit=record.unit,
        valid=record.valid,
        validity=record.validity.value,
        n_samples=record.n_samples,
        n_missing=record.n_missing,
        computed_at=record.computed_at,
        details=details,
        entity_id=record.entity_id,
        calculation_version=record.calculation_version,
    )


def metric_result_from_row(row: m.MetricResult) -> MetricRecord:
    details = dict(row.details or {})
    scenario_id = str(details.pop("scenario_id", "UNKNOWN"))
    calculation_method = str(details.pop("calculation_method", "unspecified"))
    source_artifact = details.pop("source_artifact", None)
    validity = MetricValidity(row.validity) if row.validity else (
        MetricValidity.VALID if row.valid else MetricValidity.INVALID
    )
    return MetricRecord(
        metric_id=row.metric_id,
        run_id=row.run_id,
        scenario_id=scenario_id,
        value=row.value,
        unit=row.unit,
        valid=row.valid,
        validity=validity,
        calculation_method=calculation_method,
        source_artifact=source_artifact,
        definition_version=row.definition_version,
        calculation_version=row.calculation_version or "1.0.0",
        n_samples=row.n_samples,
        n_missing=row.n_missing,
        computed_at=row.computed_at,
        entity_id=row.entity_id,
        details=details,
    )


def simulation_run_manifest_row(
    run_id: str,
    artifact_id: int,
    document: dict[str, Any],
    recorded_at: datetime,
) -> m.SimulationRunManifest:
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    return m.SimulationRunManifest(
        run_id=run_id,
        artifact_id=artifact_id,
        document=document,
        git_commit=source.get("git_commit"),
        git_dirty=source.get("git_dirty"),
        toolchain=document.get("toolchain") if isinstance(document.get("toolchain"), dict) else None,
        inputs_sha256=document.get("inputs_sha256") if isinstance(document.get("inputs_sha256"), dict) else None,
        exit_status=document.get("exit_status") if isinstance(document.get("exit_status"), int) else None,
        repetition=document.get("repetition") if isinstance(document.get("repetition"), int) else None,
        recorded_at=recorded_at,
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
