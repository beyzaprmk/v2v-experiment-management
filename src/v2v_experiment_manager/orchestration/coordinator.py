"""Application service that sequences one run.

Order (files are the primary record; the database mirrors them):

1. validate inputs (scenario enabled, command and simulation repository configured, seed)
2. collect Git provenance; refuse a dirty or unidentifiable simulation tree unless allowed
3. backend preflight (``runner.check()``)
4. create a new run directory (never reused)
5. write ``run_manifest.json`` with status ``running`` *before* execution
6. register the run in SQLite (if a database is configured)
7. execute through the backend-neutral runner
8. index artifacts, write ``artifacts.sha256``
9. atomically replace the manifest with the final status, result and artifact index
10. record the final state in SQLite

If an unexpected exception escapes after step 5, the run is recorded as ``failed`` (or
``interrupted`` for ``KeyboardInterrupt``) in the manifest and, where possible, in SQLite, and the
exception is re-raised; a run is never left looking as if it were still ``running``.

Metric calculation is not part of a run.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from v2v_experiment_manager.artifacts.hashing import sha256_file
from v2v_experiment_manager.artifacts.index import index_run_directory, write_integrity_manifest
from v2v_experiment_manager.config.command_template import render_template
from v2v_experiment_manager.config.loader import LoadedConfig, deep_merge
from v2v_experiment_manager.contracts import registry
from v2v_experiment_manager.contracts.version import CONTRACT_VERSION
from v2v_experiment_manager.database.unit_of_work import UnitOfWork
from v2v_experiment_manager.domain.enums import TERMINAL_STATUSES, BackendName, RunStatus
from v2v_experiment_manager.domain.fields import thaw
from v2v_experiment_manager.domain.models import RunResult, RunSpec
from v2v_experiment_manager.errors import ConfigurationError, ProvenanceError, RunnerError
from v2v_experiment_manager.eventlog.jsonl import JsonlEventWriter
from v2v_experiment_manager.eventlog.models import Severity, SimulationEvent
from v2v_experiment_manager.manifest.models import (
    BackendInfo,
    ConfigSourceRecord,
    ConfigurationRecord,
    ContractsRecord,
    RunManifest,
    ScenarioRecord,
    SourceProvenance,
)
from v2v_experiment_manager.manifest.writer import read_manifest, replace_manifest, write_initial_manifest
from v2v_experiment_manager.persistence import artifact_rows, run_rows, scenario_row
from v2v_experiment_manager.provenance.environment import collect_environment, filter_environment
from v2v_experiment_manager.provenance.git import GitProvenance, GitStatus, collect_git_provenance
from v2v_experiment_manager.runner.protocol import SimulationRunner, output_paths
from v2v_experiment_manager.scenario.loader import LoadedScenario
from v2v_experiment_manager.storage.layout import RunPaths, StorageLayout
from v2v_experiment_manager.utils.ids import new_run_id
from v2v_experiment_manager.utils.time import utc_now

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
        self, loaded: LoadedScenario, *, seed: int | None = None, overrides: Mapping[str, Any] | None = None
    ) -> RunResult:
        config = self.loaded_config.config
        scenario = loaded.scenario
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
        self.runner.check()

        execution = config.execution
        working_directory = (
            execution.working_directory
            if execution.working_directory.is_absolute()
            else (simulation_repository / execution.working_directory).resolve()
        )
        run_id = self.run_id_factory()
        paths = self.layout.create_run_directory(scenario.scenario_id, run_id)
        argv = render_template(
            execution.command,
            {
                "run_id": run_id,
                "scenario_id": scenario.scenario_id,
                "seed": str(seed),
                # The simulation writes only into simulation/, so its files cannot replace the
                # manager's run_manifest.json, logs or integrity manifest in the run directory.
                "output_dir": str(self.runner.process_path(paths.simulation_dir)),
                "simulation_repository": str(self.runner.process_path(simulation_repository)),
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
            scenario=ScenarioRecord.from_scenario(
                scenario,
                source_path=str(loaded.source_path) if loaded.source_path else None,
                source_sha256=loaded.source_sha256,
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
            return self._finalize(manifest, paths, result)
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
                    repository.finish_run(
                        final.run_id, status=final.status, started_at=final.result.started_at,
                        ended_at=final.result.ended_at, duration_s=final.result.duration_s,
                        return_code=final.result.return_code, timed_out=final.result.timed_out,
                        failure_reason=final.failure_reason, manifest_sha256=sha256_file(paths.manifest),
                        artifacts=artifact_rows(final.artifacts),
                    )
        except Exception:
            log.exception("could not record the aborted state of run %s in the database", initial.run_id)

    def _finalize(self, initial: RunManifest, paths: RunPaths, result: RunResult) -> RunResult:
        index = index_run_directory(paths.root, initial.run_id)
        for relative, reason in index.skipped:
            log.warning("artifact not indexed: %s (%s)", relative, reason)
        write_integrity_manifest(paths.root, index.records)
        result = result.model_copy(
            update={"manifest_path": paths.manifest, "artifact_paths": tuple(Path(r.relative_path) for r in index.records)}
        )
        fields = {name: getattr(initial, name) for name in RunManifest.model_fields}
        fields.update(
            status=result.status, updated_at=utc_now(), result=result, artifacts=index.records,
            failure_reason=result.failure_reason,
        )
        final = RunManifest(**fields)
        replace_manifest(paths.manifest, final)
        if self.unit_of_work is not None:
            with self.unit_of_work() as repository:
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
                    artifacts=artifact_rows(index.records),
                )
        log.info("run %s finished: %s", final.run_id, result.status)
        return result
