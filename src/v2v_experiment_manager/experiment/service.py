"""Registering experiments and planning run attempts (retry semantics).

Retry semantics (docs/experiment-management/domain_model.md §4):

* **new repetition** — a new ``(configuration, index, seed)`` slot. Only created by registering an
  experiment definition; never by retrying.
* **retry** — a new attempt of the *same* repetition after its latest attempt ended
  ``failed``, ``timed_out`` or ``interrupted``. Allowed while initial + retry attempts are fewer
  than ``retry_policy.max_attempts``.
* **manual rerun** — a new attempt of the same repetition on request, whatever the earlier
  outcome, with a mandatory rationale. Not limited by the retry policy, and never silent.
* **changed parameters** — a new experiment (new ``experiment_id``). Registering a changed
  definition under an existing ID is refused.

Every attempt is a new run with a new run directory: earlier evidence is never overwritten.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select

from v2v_experiment_manager.config.loader import read_yaml_mapping
from v2v_experiment_manager.database import models as m
from v2v_experiment_manager.database.unit_of_work import UnitOfWork
from v2v_experiment_manager.domain.enums import RETRYABLE_STATUSES, TERMINAL_STATUSES, AttemptReason, RunKind
from v2v_experiment_manager.domain.fields import thaw
from v2v_experiment_manager.domain.models import ExperimentScenario, RunAttempt
from v2v_experiment_manager.errors import ConfigurationError, DatabaseError
from v2v_experiment_manager.experiment.models import ExperimentDefinition, repetition_id
from v2v_experiment_manager.persistence import scenario_row, scenario_version_row
from v2v_experiment_manager.provenance.git import collect_git_provenance
from v2v_experiment_manager.scenario.loader import LoadedScenario, load_scenario, scenario_content_sha256


def canonical_sha256(document: Any) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def load_experiment_definition(path: Path) -> ExperimentDefinition:
    data = read_yaml_mapping(path)
    try:
        return ExperimentDefinition.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ConfigurationError(f"invalid experiment file {path}: {details}") from None


def _git_revision_of(path: Path) -> dict[str, Any] | None:
    provenance = collect_git_provenance(path.parent)
    return provenance.model_dump(mode="json")


@dataclass(frozen=True)
class RegistrationResult:
    experiment_id: str
    created: bool
    scenario_versions: tuple[str, ...]
    repetitions: tuple[str, ...]


def register_experiment(
    uow: Callable[[], UnitOfWork], definition: ExperimentDefinition, *, source_path: Path, now: datetime
) -> RegistrationResult:
    """Register (idempotently) an experiment with its scenario versions, configurations and repetitions."""
    base = source_path.parent
    scenarios: dict[str, LoadedScenario] = {}
    for configuration in definition.configurations:
        scenario_path = configuration.scenario if configuration.scenario.is_absolute() else (base / configuration.scenario)
        scenarios[configuration.configuration_id] = load_scenario(scenario_path.resolve())

    # The stored definition pins scenario *versions*, not file paths: moving a file does not
    # change the experiment, changing its content does.
    document = definition.model_dump(mode="json")
    for item in document["configurations"]:
        loaded = scenarios[item["configuration_id"]]
        item["scenario"] = {"path": str(loaded.source_path), "scenario_version_id": loaded.version_id}
    definition_sha256 = canonical_sha256(document)

    with uow() as repository:
        session = repository.session
        existing = session.get(m.Experiment, definition.experiment_id)
        if existing is not None:
            if existing.definition_sha256 != definition_sha256:
                raise DatabaseError(
                    f"experiment {definition.experiment_id} is already registered with a different definition; "
                    "an experiment with changed parameters or scenarios needs a new experiment_id"
                )
            reps = session.scalars(
                select(m.Repetition.repetition_id).join(m.Configuration).where(m.Configuration.experiment_id == definition.experiment_id)
            )
            return RegistrationResult(definition.experiment_id, False, tuple(s.version_id for s in scenarios.values()), tuple(reps))

        if definition.campaign is not None:
            campaign_doc = definition.campaign.model_dump(mode="json")
            campaign_sha = canonical_sha256(campaign_doc)
            campaign = session.get(m.Campaign, definition.campaign.campaign_id)
            if campaign is None:
                session.add(m.Campaign(**campaign_doc, definition_sha256=campaign_sha, created_at=now))
            elif campaign.definition_sha256 != campaign_sha:
                raise DatabaseError(f"campaign {definition.campaign.campaign_id} is already registered with a different definition")

        session.add(m.Experiment(
            experiment_id=definition.experiment_id,
            campaign_id=definition.campaign.campaign_id if definition.campaign else None,
            title=definition.title, objective=definition.objective, intended_use=definition.intended_use,
            proposed_use=definition.proposed_use, setup_rationale=definition.setup_rationale,
            reporting_information=definition.reporting_information,
            max_attempts=definition.retry_policy.max_attempts,
            definition=document, definition_sha256=definition_sha256, source_path=str(source_path.resolve()),
            created_at=now,
        ))
        session.flush()
        versions, repetitions = [], []
        for configuration in definition.configurations:
            loaded = scenarios[configuration.configuration_id]
            repository.upsert_scenario(scenario_row(loaded, now))
            session.flush()
            version = repository.register_scenario_version(
                scenario_version_row(loaded, now, source_revision=_git_revision_of(loaded.source_path) if loaded.source_path else None)
            )
            versions.append(version.scenario_version_id)
            if session.get(m.ExperimentScenario, (definition.experiment_id, version.scenario_version_id)) is None:
                session.add(m.ExperimentScenario(experiment_id=definition.experiment_id, scenario_version_id=version.scenario_version_id))
            parameters = thaw(configuration.parameters)
            if session.get(m.Configuration, configuration.configuration_id) is not None:
                raise DatabaseError(f"configuration {configuration.configuration_id} already belongs to another experiment")
            session.add(m.Configuration(
                configuration_id=configuration.configuration_id, experiment_id=definition.experiment_id,
                scenario_version_id=version.scenario_version_id, description=configuration.description,
                parameters=parameters, parameters_sha256=canonical_sha256(parameters), created_at=now,
            ))
            session.flush()
            for index, seed in enumerate(configuration.repetitions.seeds):
                rid = repetition_id(configuration.configuration_id, index)
                session.add(m.Repetition(repetition_id=rid, configuration_id=configuration.configuration_id,
                                         repetition_index=index, seed=seed, created_at=now))
                repetitions.append(rid)
        for requirement_id in definition.requirements:
            if session.get(m.Requirement, requirement_id) is None:
                raise DatabaseError(f"experiment {definition.experiment_id} references unknown requirement {requirement_id}")
            session.add(m.RequirementLink(requirement_id=requirement_id, relation="evaluated_by", experiment_id=definition.experiment_id))
        for qualification_id in definition.personnel:
            if session.get(m.PersonnelQualification, qualification_id) is None:
                raise DatabaseError(f"experiment {definition.experiment_id} references unknown qualification {qualification_id}")
            session.add(m.ExperimentPersonnel(experiment_id=definition.experiment_id, qualification_id=qualification_id))
        return RegistrationResult(definition.experiment_id, True, tuple(versions), tuple(repetitions))


@dataclass(frozen=True)
class PlannedAttempt:
    attempt: RunAttempt
    scenario: LoadedScenario
    seed: int
    parameters: dict[str, Any]


def plan_attempt(
    uow: Callable[[], UnitOfWork], repetition: str, reason: AttemptReason, *, rationale: str | None = None
) -> PlannedAttempt:
    """Decide whether a new attempt of ``repetition`` is allowed and prepare it from the stored definitions."""
    with uow() as repository:
        session = repository.session
        rep = session.get(m.Repetition, repetition)
        if rep is None:
            raise DatabaseError(f"repetition {repetition} is not registered")
        configuration = session.get(m.Configuration, rep.configuration_id)
        experiment = session.get(m.Experiment, configuration.experiment_id)
        version = session.get(m.ScenarioVersion, configuration.scenario_version_id)
        attempts = list(session.scalars(select(m.Run).where(m.Run.repetition_id == repetition).order_by(m.Run.attempt_number)))
        if any(run.status not in TERMINAL_STATUSES for run in attempts):
            raise DatabaseError(f"repetition {repetition} has an attempt that has not finished")
        latest = attempts[-1] if attempts else None
        counted = [run for run in attempts if run.attempt_reason in (AttemptReason.INITIAL, AttemptReason.RETRY)]
        if reason is AttemptReason.INITIAL:
            if attempts:
                raise DatabaseError(f"repetition {repetition} already has {len(attempts)} attempt(s); use retry or rerun")
        elif reason is AttemptReason.RETRY:
            if latest is None:
                raise DatabaseError(f"repetition {repetition} has no attempt to retry")
            if latest.status not in RETRYABLE_STATUSES:
                raise DatabaseError(f"the latest attempt of {repetition} ({latest.run_id}) is {latest.status}; only "
                                    "failed, timed-out or interrupted attempts are retried (use a manual rerun otherwise)")
            if len(counted) >= experiment.max_attempts:
                raise DatabaseError(f"repetition {repetition} reached retry_policy.max_attempts = {experiment.max_attempts}")
        elif reason is AttemptReason.MANUAL_RERUN:
            if latest is None:
                raise DatabaseError(f"repetition {repetition} has no attempt to rerun; start the initial attempt")
            if not (rationale or "").strip():
                raise ConfigurationError("a manual rerun requires a rationale")
        definition = ExperimentScenario.model_validate(version.definition)
        if scenario_content_sha256(definition) != version.content_sha256:
            raise DatabaseError(f"stored scenario version {version.scenario_version_id} does not match its content hash")
        loaded = LoadedScenario(definition, Path(version.source_path) if version.source_path else None, version.source_sha256)
        attempt = RunAttempt(
            run_kind=RunKind.SCIENTIFIC,
            experiment_id=experiment.experiment_id,
            configuration_id=configuration.configuration_id,
            repetition_id=rep.repetition_id,
            repetition_index=rep.repetition_index,
            attempt_number=(attempts[-1].attempt_number + 1) if attempts else 1,
            attempt_reason=reason,
            previous_run_id=latest.run_id if latest else None,
            rationale=rationale,
        )
        return PlannedAttempt(attempt, loaded, rep.seed, dict(configuration.parameters))


def pending_repetitions(uow: Callable[[], UnitOfWork], experiment_id: str) -> list[str]:
    """Repetitions of the experiment that have no attempt yet (in configuration and index order)."""
    with uow() as repository:
        session = repository.session
        if session.get(m.Experiment, experiment_id) is None:
            raise DatabaseError(f"experiment {experiment_id} is not registered")
        rows = session.execute(
            select(m.Repetition.repetition_id)
            .join(m.Configuration)
            .where(m.Configuration.experiment_id == experiment_id)
            .where(~select(m.Run.run_id).where(m.Run.repetition_id == m.Repetition.repetition_id).exists())
            .order_by(m.Configuration.configuration_id, m.Repetition.repetition_index)
        )
        return [row[0] for row in rows]


def experiment_status(uow: Callable[[], UnitOfWork], experiment_id: str) -> dict[str, Any]:
    """Planned, executed, failed and missing repetitions with every attempt (no attempt is hidden)."""
    with uow() as repository:
        session = repository.session
        experiment = session.get(m.Experiment, experiment_id)
        if experiment is None:
            raise DatabaseError(f"experiment {experiment_id} is not registered")
        configurations = []
        counts = {"planned": 0, "with_completed_attempt": 0, "without_attempt": 0, "only_unsuccessful_attempts": 0}
        for configuration in session.scalars(select(m.Configuration).where(m.Configuration.experiment_id == experiment_id)
                                             .order_by(m.Configuration.configuration_id)):
            reps = []
            for rep in session.scalars(select(m.Repetition).where(m.Repetition.configuration_id == configuration.configuration_id)
                                       .order_by(m.Repetition.repetition_index)):
                runs = list(session.scalars(select(m.Run).where(m.Run.repetition_id == rep.repetition_id).order_by(m.Run.attempt_number)))
                counts["planned"] += 1
                if not runs:
                    counts["without_attempt"] += 1
                elif any(r.status == "completed" for r in runs):
                    counts["with_completed_attempt"] += 1
                else:
                    counts["only_unsuccessful_attempts"] += 1
                reps.append({
                    "repetition_id": rep.repetition_id, "index": rep.repetition_index, "seed": rep.seed,
                    "attempts": [{"run_id": r.run_id, "attempt": r.attempt_number, "reason": r.attempt_reason,
                                  "status": r.status, "integrity": r.integrity_status, "cleanup": r.cleanup_status,
                                  "previous_run_id": r.previous_run_id, "rationale": r.attempt_rationale} for r in runs],
                })
            configurations.append({"configuration_id": configuration.configuration_id,
                                   "scenario_version_id": configuration.scenario_version_id,
                                   "parameters": configuration.parameters, "repetitions": reps})
        return {"experiment_id": experiment_id, "max_attempts": experiment.max_attempts, "counts": counts,
                "configurations": configurations}
