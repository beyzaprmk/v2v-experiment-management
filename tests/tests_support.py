"""Builders for valid model instances used by several test modules."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from v2v_experiment_manager.contracts import registry
from v2v_experiment_manager.domain.enums import BackendName, RunKind, RunStatus
from v2v_experiment_manager.domain.models import ExperimentScenario, RunAttempt, RunResult, RunSpec
from v2v_experiment_manager.manifest.models import (
    BackendInfo,
    ConfigSourceRecord,
    ConfigurationRecord,
    ContractsRecord,
    RunManifest,
    ScenarioRecord,
    SourceProvenance,
)
from v2v_experiment_manager.provenance.environment import EnvironmentSnapshot, collect_platform
from v2v_experiment_manager.provenance.git import GitProvenance, GitStatus

T0 = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
SHA = "0" * 64


def sample_spec(tmp_path: Path, run_id: str = "run-1") -> RunSpec:
    return RunSpec(
        run_id=run_id, scenario_id="SCN-001", seed=7, parameters={"platoon_size": 4},
        simulation_repository=tmp_path, working_directory=tmp_path, output_directory=tmp_path / "out",
        argv=["sim"], environment={}, timeout_s=5,
    )


def sample_manifest(tmp_path: Path, *, finished: bool = False) -> RunManifest:
    spec = sample_spec(tmp_path)
    git = GitProvenance(status=GitStatus.VERIFIED, path=str(tmp_path), commit="a" * 40, branch="main",
                        dirty=False, changed_paths=0)
    result = None
    if finished:
        result = RunResult(
            run_id=spec.run_id, backend=BackendName.LOCAL, status=RunStatus.COMPLETED, return_code=0,
            duration_s=1.0, timed_out=False, started_at=T0, ended_at=T0 + timedelta(seconds=1),
            stdout_path=tmp_path / "out" / "stdout.log", stderr_path=tmp_path / "out" / "stderr.log",
        )
    return RunManifest(
        run_id=spec.run_id, scenario_id=spec.scenario_id, seed=spec.seed,
        status=RunStatus.COMPLETED if finished else RunStatus.RUNNING,
        attempt=RunAttempt(run_kind=RunKind.AD_HOC),
        created_at=T0, updated_at=T0 + timedelta(seconds=2),
        scenario=ScenarioRecord.from_scenario(
            ExperimentScenario(scenario_id="SCN-001", name="Test", configuration_version="1", parameters={"platoon_size": 4}),
            source_path=None, source_sha256=None,
        ),
        request=spec,
        result=result,
        backend=BackendInfo(name=BackendName.LOCAL),
        provenance=SourceProvenance(manager=git, simulation=git),
        environment=EnvironmentSnapshot(platform=collect_platform(), tool_versions={}),
        configuration=ConfigurationRecord(sources=(ConfigSourceRecord(path="/c.yaml", sha256=SHA),), effective_sha256=SHA),
        contracts=ContractsRecord(version="1.1.0", schema_sha256=registry.schema_sha256()),
    )
