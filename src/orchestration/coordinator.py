"""Application service that sequences one run.

Order (files are the primary record; the database mirrors them):

1. validate inputs (scenario enabled, command and simulation repository configured, seed)
2. collect Git provenance; refuse a dirty or unidentifiable simulation tree unless allowed
3. backend preflight (``runner.check()``)
4. create a new run directory (never reused)
5. write ``run_manifest.json`` with status ``running`` *before* execution
6. register the run in SQLite (if a database is configured)
7. execute through the backend-neutral runner
8. wait until the run directory is quiescent (process cleanup must already be verified by the
   runner), index and hash the artifacts, write ``artifacts.sha256`` and assess integrity:
   ``verified`` only if cleanup was verified, the directory was quiescent and nothing changed
   while hashing (``artifacts.quiescence``)
9. atomically replace the manifest with the final status, result, integrity and artifact index
10. record the final state in SQLite, with the manager's own warnings as execution messages

A run is ``scientific`` only when it is an attempt of an experiment repetition (``RunAttempt``,
prepared by ``experiment.service``); then the database is mandatory. Other runs are
``ad_hoc`` or ``infrastructure_validation`` and never belong to an experiment.

If an unexpected exception escapes after step 5, the run is recorded as ``failed`` (or
``interrupted`` for ``KeyboardInterrupt``) in the manifest and, where possible, in SQLite, and the
exception is re-raised; a run is never left looking as if it were still ``running``.

Metric calculation is not part of a run.
"""

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from artifacts.hashing import sha256_file
from artifacts.index import EXCLUDED_TOP_LEVEL, index_run_directory, write_integrity_manifest
from artifacts.quiescence import (
    IntegrityAssessment,
    assess_integrity,
    snapshot,
    wait_for_quiescence,
)
from config.command_template import render_template
from config.loader import LoadedConfig, deep_merge
from config.profiles import PreflightCheckResult, ResolvedExecutionPlan
from config.resolver import ConfigurationResolver, ExecutionPlanBuilder
from contracts import registry
from contracts.integration import build_execution_request, validate_run_evidence
from contracts.version import CONTRACT_VERSION
from database.unit_of_work import UnitOfWork
from domain.enums import (
    TERMINAL_STATUSES,
    BackendName,
    CleanupStatus,
    IntegrityStatus,
    MessageSeverity,
    RunKind,
    RunStatus,
)
from domain.fields import thaw
from domain.models import RunAttempt, RunResult, RunSpec
from errors import ConfigurationError, ProvenanceError, RunnerError
from eventlog.jsonl import JsonlEventWriter
from eventlog.models import Severity, SimulationEvent
from manifest.models import (
    BackendInfo,
    ConfigSourceRecord,
    ConfigurationRecord,
    ContractsRecord,
    RunManifest,
    ScenarioRecord,
    SourceProvenance,
)
from manifest.writer import read_manifest, replace_manifest, write_initial_manifest
from persistence import (
    artifact_rows,
    manager_message_rows,
    run_rows,
    scenario_row,
    scenario_version_row,
    simulation_run_manifest_row,
)
from provenance.environment import collect_environment, filter_environment
from provenance.git import GitProvenance, GitStatus, collect_git_provenance
from runner.factory import create_runner_for_plan
from runner.gui import GuiProviderRegistry, default_gui_registry
from runner.protocol import SimulationRunner, output_paths
from scenario.loader import LoadedScenario
from storage.atomic import atomic_write_text
from storage.layout import RunPaths, StorageLayout
from utils.ids import new_run_id
from utils.time import utc_now

log = logging.getLogger(__name__)


@dataclass
class RunCoordinator:
    loaded_config: LoadedConfig
    layout: StorageLayout
    runner: SimulationRunner
    manager_repository: Path | None
    unit_of_work: Callable[[], UnitOfWork] | None = None
    environ: Mapping[str, str] = field(default_factory=dict)
    run_id_factory: Callable[[], str] = new_run_id
    gui_registry: GuiProviderRegistry = field(default_factory=lambda: default_gui_registry)
    _warnings: list[str] = field(default_factory=list, init=False, repr=False)

    # -- preparation -------------------------------------------------------------------------

    def _simulation_repository(self) -> Path:
        path = self.loaded_config.config.simulation.repository_path
        if path is None:
            raise ConfigurationError("simulation.repository_path is not configured")
        if not path.is_dir():
            raise ConfigurationError(f"simulation repository does not exist: {path}")
        return path

    def _check_simulation_source(self, provenance: GitProvenance) -> None:
        if self.loaded_config.config.simulation.allow_dirty:
            if provenance.status is not GitStatus.VERIFIED or provenance.dirty:
                log.warning("running against an unverified or dirty simulation tree (allow_dirty: true)")
            return
        if provenance.status is not GitStatus.VERIFIED:
            raise ProvenanceError(
                f"simulation source cannot be identified ({provenance.status}: {provenance.detail}); "
                "set simulation.allow_dirty: true to run anyway (the state is recorded)"
            )
        if provenance.dirty:
            raise ProvenanceError(
                f"simulation repository has {provenance.changed_paths} uncommitted change(s); commit them or "
                "set simulation.allow_dirty: true (the diff hash is recorded)"
            )

    def _manager_provenance(self) -> GitProvenance:
        if self.manager_repository is None:
            return GitProvenance(status=GitStatus.NOT_A_REPOSITORY, path="<unknown>", detail="manager repository location unknown")
        return collect_git_provenance(self.manager_repository)

    # -- execution ---------------------------------------------------------------------------

    def execute(
        self,
        loaded: LoadedScenario,
        *,
        seed: int | None = None,
        overrides: Mapping[str, Any] | None = None,
        attempt: RunAttempt | None = None,
    ) -> RunResult:
        config = self.loaded_config.config
        scenario = loaded.scenario
        attempt = attempt or RunAttempt(run_kind=RunKind.AD_HOC)
        if attempt.run_kind is RunKind.SCIENTIFIC and self.unit_of_work is None:
            raise ConfigurationError("a scientific run must be registered in the database (do not use --no-db)")
        if not scenario.enabled:
            raise ConfigurationError(f"scenario {scenario.scenario_id} is disabled")
        if config.execution.command is None:
            raise ConfigurationError("execution.command is not configured; the simulation command line must be set")
        seed = seed if seed is not None else config.defaults.seed
        if seed is None:
            raise ConfigurationError("no seed given and defaults.seed is not configured")
        simulation_repository = self._simulation_repository()
        parameters = deep_merge(deep_merge(config.defaults.parameters, thaw(scenario.parameters)), overrides or {})

        simulation_git = collect_git_provenance(simulation_repository)
        self._check_simulation_source(simulation_git)
        manager_git = self._manager_provenance()
        self._warnings = []
        if manager_git.status is not GitStatus.VERIFIED or manager_git.dirty:
            self._warnings.append(
                f"experiment manager source not reproducible from a commit: status={manager_git.status.value}, "
                f"dirty={manager_git.dirty}, changed_paths={manager_git.changed_paths}"
            )
        if simulation_git.status is not GitStatus.VERIFIED or simulation_git.dirty:
            self._warnings.append(
                f"simulation source not reproducible from a commit: status={simulation_git.status.value}, "
                f"dirty={simulation_git.dirty}, changed_paths={simulation_git.changed_paths}, diff_sha256={simulation_git.diff_sha256}"
            )
        self.runner.check()

        execution = config.execution
        working_directory = (
            execution.working_directory
            if execution.working_directory.is_absolute()
            else (simulation_repository / execution.working_directory).resolve()
        )
        run_id = self.run_id_factory()
        paths = self.layout.create_run_directory(scenario.scenario_id, run_id)
        output_dir_view = str(self.runner.process_path(paths.simulation_dir))
        request_path_view = str(self.runner.process_path(paths.execution_request))
        if scenario.simulation is not None:
            req_doc = build_execution_request(
                run_id=run_id,
                scenario_id=scenario.scenario_id,
                seed=seed,
                execution_mode="headless",
                ini_file=scenario.simulation.ini_file,
                config_name=scenario.simulation.config_name,
                parameters=parameters,
                output_dir=output_dir_view,
                required_artifact_types=scenario.evidence.required_artifact_types,
                required_telemetry_groups=scenario.evidence.required_telemetry_groups,
                optional_telemetry_groups=scenario.evidence.optional_telemetry_groups,
            )
            atomic_write_text(paths.execution_request, json.dumps(req_doc, indent=2, ensure_ascii=False) + "\n")
        argv = render_template(
            execution.command,
            {
                "run_id": run_id,
                "scenario_id": scenario.scenario_id,
                "seed": str(seed),
                # The simulation writes only into simulation/, so its files cannot replace the
                # manager's run_manifest.json, logs or integrity manifest in the run directory.
                "output_dir": output_dir_view,
                "simulation_repository": str(self.runner.process_path(simulation_repository)),
                "execution_request": request_path_view,
            },
            parameters,
        )
        spec = RunSpec(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
            seed=seed,
            parameters=parameters,
            simulation_repository=simulation_repository,
            working_directory=working_directory,
            output_directory=paths.root,
            argv=argv,
            environment=self.runner.process_environment(self.environ, execution.environment_allowlist, execution.environment),
            timeout_s=execution.timeout_s,
        )
        skip_tools = (
            "tool versions are not queried for the docker backend (host tools do not describe the container)"
            if self.runner.backend is BackendName.DOCKER
            else None
        )
        environment = collect_environment(
            config.provenance, filter_environment(self.environ, execution.environment_allowlist), skip_tools_reason=skip_tools
        )
        created_at = utc_now()
        manifest = RunManifest(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
            seed=seed,
            status=RunStatus.RUNNING,
            created_at=created_at,
            updated_at=created_at,
            attempt=attempt,
            scenario=ScenarioRecord.from_scenario(
                scenario,
                source_path=str(loaded.source_path) if loaded.source_path else None,
                source_sha256=loaded.source_sha256,
                version_id=loaded.version_id,
                content_sha256=loaded.content_sha256,
            ),
            request=spec,
            backend=BackendInfo(name=self.runner.backend, details=dict(self.runner.describe())),
            provenance=SourceProvenance(manager=manager_git, simulation=simulation_git),
            environment=environment,
            configuration=ConfigurationRecord(
                sources=tuple(ConfigSourceRecord(path=str(s.path), sha256=s.sha256) for s in self.loaded_config.sources),
                effective_sha256=self.loaded_config.effective_sha256,
            ),
            contracts=ContractsRecord(version=CONTRACT_VERSION, schema_sha256=registry.schema_sha256()),
        )
        write_initial_manifest(paths.manifest, manifest)
        result: RunResult | None = None
        try:
            if self.unit_of_work is not None:
                with self.unit_of_work() as repository:
                    repository.upsert_scenario(scenario_row(loaded, created_at))
                    repository.register_scenario_version(scenario_version_row(loaded, created_at))
                    repository.add_run(*run_rows(manifest, paths.root))

            with JsonlEventWriter(paths.manager_events) as events:
                events.write(self._event(spec, "run.started", {"argv": list(spec.argv), "backend": self.runner.backend.value}))
                result = self._run(spec)
                events.write(
                    self._event(
                        spec,
                        "run.finished",
                        {"status": result.status.value, "return_code": result.return_code, "duration_s": result.duration_s},
                        Severity.INFO if result.status is RunStatus.COMPLETED else Severity.ERROR,
                    )
                )
            return self._finalize(manifest, paths, result, scenario=scenario)
        except BaseException as exc:
            self._record_abort(manifest, paths, result, exc)
            raise

    def _run(self, spec: RunSpec) -> RunResult:
        try:
            return self.runner.execute(spec)
        except RunnerError as exc:
            now = utc_now()
            stdout_path, stderr_path = output_paths(spec)
            return RunResult(
                run_id=spec.run_id, backend=self.runner.backend, status=RunStatus.FAILED, return_code=None,
                duration_s=0.0, timed_out=False, started_at=now, ended_at=now, stdout_path=stdout_path,
                stderr_path=stderr_path, failure_reason=f"runner error before execution: {exc}",
            )

    @staticmethod
    def _event(spec: RunSpec, event_type: str, payload: dict[str, Any], severity: Severity = Severity.INFO) -> SimulationEvent:
        return SimulationEvent(
            run_id=spec.run_id, scenario_id=spec.scenario_id, wall_time=utc_now(), component="manager",
            event_type=event_type, severity=severity, payload=payload,
        )

    def _record_abort(self, initial: RunManifest, paths: RunPaths, result: RunResult | None, exc: BaseException) -> None:
        """Best effort: give a run that was cut short by ``exc`` a terminal state. Never raises."""
        log.error("run %s aborted by %s: %s", initial.run_id, type(exc).__name__, exc)
        reason = f"experiment manager error: {type(exc).__name__}: {exc}"
        try:
            current = read_manifest(paths.manifest)
            if current.status in TERMINAL_STATUSES:
                final = current  # finalization already wrote the manifest; keep it
            else:
                if result is None:
                    now = utc_now()
                    stdout_path, stderr_path = output_paths(initial.request)
                    result = RunResult(
                        run_id=initial.run_id, backend=self.runner.backend, status=RunStatus.FAILED, return_code=None,
                        duration_s=0.0, timed_out=False, started_at=now, ended_at=now,
                        stdout_path=stdout_path, stderr_path=stderr_path,
                    )
                status = result.status
                if isinstance(exc, KeyboardInterrupt) and status is not RunStatus.TIMED_OUT:
                    status = RunStatus.INTERRUPTED
                elif status is RunStatus.COMPLETED:
                    status = RunStatus.FAILED  # the process succeeded, but its evidence was not fully recorded
                combined = f"{result.failure_reason}; {reason}" if result.failure_reason else reason
                result = RunResult(**{**dict(result), "status": status, "failure_reason": combined,
                                      "manifest_path": paths.manifest})
                fields = {name: getattr(initial, name) for name in RunManifest.model_fields}
                fields.update(status=status, updated_at=utc_now(), result=result, artifacts=(), failure_reason=combined)
                final = RunManifest(**fields)
                replace_manifest(paths.manifest, final)
        except Exception:
            log.exception("could not record the aborted state of run %s in its manifest", initial.run_id)
            return
        if self.unit_of_work is None or final.result is None:
            return
        try:
            with self.unit_of_work() as repository:
                run = repository.get_run(final.run_id)
                if run is not None and run.status not in TERMINAL_STATUSES:
                    cleanup = final.result.process_cleanup
                    repository.finish_run(
                        final.run_id, status=final.status, started_at=final.result.started_at,
                        ended_at=final.result.ended_at, duration_s=final.result.duration_s,
                        return_code=final.result.return_code, timed_out=final.result.timed_out,
                        failure_reason=final.failure_reason, manifest_sha256=sha256_file(paths.manifest),
                        artifacts=artifact_rows(final.artifacts),
                        cleanup_status=cleanup.status if cleanup else None,
                        process_cleanup=cleanup.model_dump(mode="json") if cleanup else None,
                        integrity_status=IntegrityStatus.UNVERIFIED,
                        integrity_reasons=[reason],
                    )
                    repository.add_execution_messages(
                        manager_message_rows(final.run_id, [(MessageSeverity.ERROR, "coordinator", reason)], utc_now())
                    )
        except Exception:
            log.exception("could not record the aborted state of run %s in the database", initial.run_id)

    def _hash_after_quiescence(self, paths: RunPaths, result: RunResult) -> tuple[Any, IntegrityAssessment]:
        """Index the run directory only after its processes are gone and it has stopped changing."""
        execution = self.loaded_config.config.execution
        cleanup = result.process_cleanup
        quiescence = None
        if cleanup is not None and cleanup.status is CleanupStatus.VERIFIED:
            quiescence = wait_for_quiescence(
                paths.root, quiet_period_s=execution.quiescence_s, timeout_s=execution.quiescence_timeout_s,
                exclude=EXCLUDED_TOP_LEVEL,
            )
        before = quiescence.final if quiescence else snapshot(paths.root, EXCLUDED_TOP_LEVEL)
        index = index_run_directory(paths.root, result.run_id)
        changed = snapshot(paths.root, EXCLUDED_TOP_LEVEL) != before
        integrity = assess_integrity(cleanup, quiescence, changed_during_hashing=changed,
                                     quiet_period_s=execution.quiescence_s)
        return index, integrity

    def _manager_messages(self, result: RunResult, integrity: IntegrityAssessment) -> list[tuple[MessageSeverity, str, str]]:
        messages = [(MessageSeverity.WARNING, "provenance", w) for w in self._warnings]
        cleanup = result.process_cleanup
        if cleanup is not None:
            severity = MessageSeverity.WARNING if cleanup.status is CleanupStatus.VERIFIED else MessageSeverity.ERROR
            for note in cleanup.notes:
                messages.append((severity, "process_cleanup", note))
            for survivor in cleanup.survivors:
                messages.append((MessageSeverity.ERROR, "process_cleanup", f"survived termination: {survivor}"))
        for reason in integrity.reasons:
            messages.append((MessageSeverity.ERROR, "artifact_integrity", f"integrity unverified: {reason}"))
        if result.failure_reason:
            messages.append((MessageSeverity.ERROR, "runner", result.failure_reason))
        return messages

    def _finalize(
        self,
        initial: RunManifest,
        paths: RunPaths,
        result: RunResult,
        *,
        scenario: Any | None = None,
    ) -> RunResult:
        index, integrity = self._hash_after_quiescence(paths, result)
        extra_messages: list[tuple[MessageSeverity, str, str]] = []
        for relative, reason in index.skipped:
            log.warning("artifact not indexed: %s (%s)", relative, reason)
            extra_messages.append((MessageSeverity.WARNING, "artifact_index", f"artifact not indexed: {relative} ({reason})"))
        if integrity.status is not IntegrityStatus.VERIFIED:
            log.warning("run %s: artifact integrity unverified: %s", initial.run_id, "; ".join(integrity.reasons))
        write_integrity_manifest(paths.root, index.records)
        result = result.model_copy(
            update={"manifest_path": paths.manifest, "artifact_paths": tuple(Path(r.relative_path) for r in index.records)}
        )
        fields = {name: getattr(initial, name) for name in RunManifest.model_fields}
        fields.update(
            status=result.status, updated_at=utc_now(), result=result, artifacts=index.records,
            integrity=integrity, failure_reason=result.failure_reason,
        )
        final = RunManifest(**fields)
        replace_manifest(paths.manifest, final)
        if self.unit_of_work is not None:
            now = utc_now()
            evidence = getattr(scenario, "evidence", None)
            sim_manifest_doc: dict[str, Any] | None = None
            sim_manifest_path = paths.simulation_dir / paths.manifest.name

            # Always run MSC-IC-001 evidence validation (including when simulation manifest is missing)
            # whenever the scenario declares evidence requirements OR a simulation manifest exists.
            has_evidence_reqs = bool(
                evidence
                and (
                    evidence.required_artifact_types
                    or evidence.required_telemetry_groups
                    or evidence.optional_telemetry_groups
                )
            )
            if sim_manifest_path.is_file() or has_evidence_reqs:
                sim_validation = validate_run_evidence(
                    paths.root,
                    expected_run_id=final.run_id,
                    expected_scenario_id=final.scenario_id,
                    required_artifact_types=evidence.required_artifact_types if evidence else (),
                    required_telemetry_groups=evidence.required_telemetry_groups if evidence else (),
                    optional_telemetry_groups=evidence.optional_telemetry_groups if evidence else (),
                )
                for issue in sim_validation.issues:
                    sev = MessageSeverity.ERROR if issue.severity == "error" else MessageSeverity.WARNING
                    extra_messages.append((sev, "simulation_manifest", f"[{issue.code}] {issue.message}"))
                if sim_manifest_path.is_file():
                    try:
                        parsed = json.loads(sim_manifest_path.read_text(encoding="utf-8"))
                        if isinstance(parsed, dict):
                            sim_manifest_doc = parsed
                    except (OSError, ValueError):
                        pass

            with self.unit_of_work() as repository:
                db_artifacts = artifact_rows(index.records)
                repository.finish_run(
                    final.run_id,
                    status=result.status,
                    started_at=result.started_at,
                    ended_at=result.ended_at,
                    duration_s=result.duration_s,
                    return_code=result.return_code,
                    timed_out=result.timed_out,
                    failure_reason=result.failure_reason,
                    manifest_sha256=sha256_file(paths.manifest),
                    artifacts=db_artifacts,
                    cleanup_status=result.process_cleanup.status if result.process_cleanup else None,
                    process_cleanup=result.process_cleanup.model_dump(mode="json") if result.process_cleanup else None,
                    integrity_status=integrity.status,
                    integrity_reasons=list(integrity.reasons),
                )
                if sim_manifest_doc is not None:
                    repository.session.flush()
                    sim_art = next(
                        (a for a in db_artifacts if a.relative_path == f"simulation/{paths.manifest.name}"),
                        None,
                    )
                    if sim_art is not None and sim_art.id is not None:
                        repository.add_simulation_run_manifest(
                            simulation_run_manifest_row(final.run_id, sim_art.id, sim_manifest_doc, now)
                        )
                all_messages = [*self._manager_messages(result, integrity), *extra_messages]
                repository.add_execution_messages(manager_message_rows(final.run_id, all_messages, now))
        log.info("run %s finished: %s (integrity %s)", final.run_id, result.status, integrity.status)
        return result

    # -- multi-user configuration-driven execution -------------------------------------------

    def plan_run(
        self,
        loaded: LoadedScenario,
        *,
        seed: int | None = None,
        environment_ref: str | Path | None = None,
        execution_profile_ref: str | Path | None = None,
        overrides: Mapping[str, Any] | None = None,
        run_overrides: Mapping[str, Any] | None = None,
        run_preflight: bool = True,
        base_dir: Path | None = None,
    ) -> ResolvedExecutionPlan:
        """Build an inspectable ``ResolvedExecutionPlan`` (dry-run / preflight without launching)."""
        resolver = ConfigurationResolver(
            self.loaded_config,
            base_dir=base_dir or self.manager_repository or Path.cwd(),
            environ=self.environ,
        )
        builder = ExecutionPlanBuilder(resolver)
        run_id = self.run_id_factory()
        planned_host_dir = self.layout.run_directory(loaded.scenario.scenario_id, run_id)
        plan = builder.build(
            loaded,
            run_id=run_id,
            host_output_directory=planned_host_dir,
            seed=seed,
            environment_ref=environment_ref,
            execution_profile_ref=execution_profile_ref,
            parameter_overrides=overrides,
            run_overrides=run_overrides,
        )
        if not run_preflight:
            return plan

        checks: list[PreflightCheckResult] = []
        gui_check = self.gui_registry.get(plan.gui_provider).validate(plan.gui_settings)
        checks.append(gui_check)
        plan_runner = create_runner_for_plan(plan)
        if hasattr(plan_runner, "validate_plan"):
            checks.extend(plan_runner.validate_plan(plan))
        else:
            try:
                plan_runner.check()
                checks.append(PreflightCheckResult(name="backend.check", passed=True, message="backend check passed"))
            except RunnerError as exc:
                checks.append(PreflightCheckResult(name="backend.check", passed=False, message=str(exc)))
        return plan.model_copy(update={"validation_results": tuple(checks)})

    def execute_with_plan(
        self,
        loaded: LoadedScenario,
        plan: ResolvedExecutionPlan,
        *,
        attempt: RunAttempt | None = None,
        plan_runner: SimulationRunner | None = None,
    ) -> RunResult:
        """Execute a simulation run from a ``ResolvedExecutionPlan`` through the full lifecycle."""
        config = self.loaded_config.config
        scenario = loaded.scenario
        attempt = attempt or RunAttempt(run_kind=RunKind.AD_HOC)
        if attempt.run_kind is RunKind.SCIENTIFIC and self.unit_of_work is None:
            raise ConfigurationError("a scientific run must be registered in the database (do not use --no-db)")
        if not scenario.enabled:
            raise ConfigurationError(f"scenario {scenario.scenario_id} is disabled")

        # 1. Provenance check (simulation repo if configured).
        simulation_repository = config.simulation.repository_path
        if simulation_repository is not None:
            if not simulation_repository.is_dir():
                raise ConfigurationError(f"simulation repository does not exist: {simulation_repository}")
            simulation_git = collect_git_provenance(simulation_repository)
            self._check_simulation_source(simulation_git)
        else:
            simulation_git = GitProvenance(
                status=GitStatus.NOT_A_REPOSITORY,
                path=plan.effective_working_directory,
                detail="simulation repository path not configured on host",
            )
            self._check_simulation_source(simulation_git)

        manager_git = self._manager_provenance()
        self._warnings = []
        if manager_git.status is not GitStatus.VERIFIED or manager_git.dirty:
            self._warnings.append(
                f"experiment manager source not reproducible from a commit: status={manager_git.status.value}, "
                f"dirty={manager_git.dirty}, changed_paths={manager_git.changed_paths}"
            )
        if simulation_git.status is not GitStatus.VERIFIED or simulation_git.dirty:
            self._warnings.append(
                f"simulation source not reproducible from a commit: status={simulation_git.status.value}, "
                f"dirty={simulation_git.dirty}, changed_paths={simulation_git.changed_paths}, diff_sha256={simulation_git.diff_sha256}"
            )

        # 2. GUI preflight (never silently downgrades to headless).
        gui_result = self.gui_registry.validate_or_raise(plan.gui_provider, plan.gui_settings)

        # 3. Backend selection & preflight validation.
        runner = plan_runner or create_runner_for_plan(plan)
        preflight_results: list[PreflightCheckResult] = [gui_result]
        if hasattr(runner, "validate_plan"):
            backend_checks = runner.validate_plan(plan)
            preflight_results.extend(backend_checks)
            failed = [c for c in backend_checks if not c.passed]
            if failed:
                summary = "; ".join(f"{c.name}: {c.message}" for c in failed)
                raise RunnerError(f"environment preflight failed: {summary}")
        else:
            runner.check()
            preflight_results.append(PreflightCheckResult(name="backend.check", passed=True, message="ok"))

        # Update plan with live preflight results & container image if inspected.
        backend_desc = dict(runner.describe())
        updated_image = backend_desc.get("image") or plan.docker_image
        resolved_plan = plan.model_copy(
            update={
                "docker_image": updated_image,
                "validation_results": tuple(preflight_results),
            }
        )

        # 4. Create run directory (never reused) and persist redacted execution plan + universal execution request.
        paths = self.layout.create_run_directory(scenario.scenario_id, resolved_plan.run_id)
        resolved_plan = resolved_plan.model_copy(update={"host_output_directory": paths.root})
        atomic_write_text(
            paths.execution_plan,
            json.dumps(resolved_plan.redacted_dict(), indent=2, ensure_ascii=False) + "\n",
        )
        if resolved_plan.execution_request is not None:
            atomic_write_text(
                paths.execution_request,
                json.dumps(resolved_plan.execution_request, indent=2, ensure_ascii=False) + "\n",
            )

        # 5. Build RunSpec and initial Manager RunManifest (separate from simulation's run_manifest.json).
        effective_sim_repo = simulation_repository or paths.root
        final_argv = (
            (resolved_plan.final_executable, *resolved_plan.final_arguments)
            if resolved_plan.final_executable is not None
            else (resolved_plan.shell, "-c", resolved_plan.final_shell_command or "")
        )
        spec = RunSpec(
            run_id=resolved_plan.run_id,
            scenario_id=scenario.scenario_id,
            seed=resolved_plan.seed,
            parameters=resolved_plan.parameters,
            simulation_repository=effective_sim_repo,
            working_directory=effective_sim_repo,
            output_directory=paths.root,
            argv=final_argv,
            environment=resolved_plan.environment,
            timeout_s=resolved_plan.timeout_s,
        )
        skip_tools = (
            "tool versions are not queried for the docker backend (host tools do not describe the container)"
            if runner.backend is BackendName.DOCKER
            else None
        )
        environment = collect_environment(
            config.provenance,
            filter_environment(self.environ, config.execution.environment_allowlist),
            skip_tools_reason=skip_tools,
        )
        backend_details: dict[str, Any] = {
            **backend_desc,
            "environment_profile_id": resolved_plan.environment_id,
            "execution_profile_id": resolved_plan.execution_profile_id,
            "shell": resolved_plan.shell,
            "effective_working_directory": resolved_plan.effective_working_directory,
            "output_directory": resolved_plan.output_directory,
            "gui_provider": resolved_plan.gui_provider,
            "gui_settings": resolved_plan.gui_settings,
            "dependency_versions": resolved_plan.dependency_versions,
            "init_steps": [s.model_dump(mode="json") for s in resolved_plan.init_steps],
            "preflight_results": [r.model_dump(mode="json") for r in resolved_plan.validation_results],
            "execution_plan_file": paths.execution_plan.name,
        }
        created_at = utc_now()
        manifest = RunManifest(
            run_id=resolved_plan.run_id,
            scenario_id=scenario.scenario_id,
            seed=resolved_plan.seed,
            status=RunStatus.RUNNING,
            created_at=created_at,
            updated_at=created_at,
            attempt=attempt,
            scenario=ScenarioRecord.from_scenario(
                scenario,
                source_path=str(loaded.source_path) if loaded.source_path else None,
                source_sha256=loaded.source_sha256,
                version_id=loaded.version_id,
                content_sha256=loaded.content_sha256,
            ),
            request=spec,
            backend=BackendInfo(name=runner.backend, details=backend_details),
            provenance=SourceProvenance(manager=manager_git, simulation=simulation_git),
            environment=environment,
            configuration=ConfigurationRecord(
                sources=tuple(ConfigSourceRecord(path=str(s.path), sha256=s.sha256) for s in self.loaded_config.sources),
                effective_sha256=self.loaded_config.effective_sha256,
            ),
            contracts=ContractsRecord(version=CONTRACT_VERSION, schema_sha256=registry.schema_sha256()),
        )
        write_initial_manifest(paths.manifest, manifest)
        result: RunResult | None = None
        try:
            if self.unit_of_work is not None:
                with self.unit_of_work() as repository:
                    repository.upsert_scenario(scenario_row(loaded, created_at))
                    repository.register_scenario_version(scenario_version_row(loaded, created_at))
                    repository.add_run(*run_rows(manifest, paths.root))

            with JsonlEventWriter(paths.manager_events) as events:
                events.write(
                    self._event(
                        spec,
                        "run.started",
                        {
                            "argv": list(spec.argv),
                            "backend": runner.backend.value,
                            "environment_id": resolved_plan.environment_id,
                            "execution_profile_id": resolved_plan.execution_profile_id,
                            "gui_provider": resolved_plan.gui_provider,
                        },
                    )
                )
                try:
                    if hasattr(runner, "execute_plan"):
                        result = runner.execute_plan(resolved_plan)
                    else:
                        result = runner.execute(spec)
                except RunnerError as exc:
                    now = utc_now()
                    stdout_path, stderr_path = output_paths(spec)
                    result = RunResult(
                        run_id=spec.run_id,
                        backend=runner.backend,
                        status=RunStatus.FAILED,
                        return_code=None,
                        duration_s=0.0,
                        timed_out=False,
                        started_at=now,
                        ended_at=now,
                        stdout_path=stdout_path,
                        stderr_path=stderr_path,
                        failure_reason=f"runner error before execution: {exc}",
                    )
                events.write(
                    self._event(
                        spec,
                        "run.finished",
                        {"status": result.status.value, "return_code": result.return_code, "duration_s": result.duration_s},
                        Severity.INFO if result.status is RunStatus.COMPLETED else Severity.ERROR,
                    )
                )
            return self._finalize(manifest, paths, result, scenario=scenario)
        except BaseException as exc:
            self._record_abort(manifest, paths, result, exc)
            raise
