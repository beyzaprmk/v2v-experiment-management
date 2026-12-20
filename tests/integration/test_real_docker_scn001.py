"""Real Docker integration test executing SCN-001 inside the existing `sumo-project` container.

Separated from mock-based tests. Run explicitly with:
    V2V_RUN_REAL_DOCKER_TESTS=1 .venv/bin/pytest tests/integration/test_real_docker_scn001.py -v -s

Does NOT rebuild or recreate any container and does NOT modify the simulation repository.
"""

import json
import os
import shutil
from pathlib import Path

import pytest
import yaml

from v2v_experiment_manager.artifacts.index import verify_run_directory
from v2v_experiment_manager.config.loader import load_app_config
from v2v_experiment_manager.database import UnitOfWork, create_sqlite_engine, session_factory
from v2v_experiment_manager.database.migrations import upgrade
from v2v_experiment_manager.domain.enums import BackendName, CleanupStatus, IntegrityStatus, RunStatus
from v2v_experiment_manager.manifest.writer import read_manifest
from v2v_experiment_manager.orchestration.coordinator import RunCoordinator
from v2v_experiment_manager.runner.factory import create_runner
from v2v_experiment_manager.scenario.loader import load_scenario
from v2v_experiment_manager.storage.layout import StorageLayout

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIGS_DIR = REPO_ROOT / "configs"
HOST_MOUNT_ROOT = Path("/Users/beyzaparmak/V2V-Project")
SIM_REPO_HOST = Path("/Users/beyzaparmak/Desktop/codes/v2v-platooning-simulation")

pytestmark = pytest.mark.skipif(
    os.environ.get("V2V_RUN_REAL_DOCKER_TESTS") != "1",
    reason="Real Docker integration test (set V2V_RUN_REAL_DOCKER_TESTS=1 to run)",
)


def test_real_docker_scn001_end_to_end_and_restart_persistence(tmp_path):
    assert HOST_MOUNT_ROOT.is_dir(), f"Expected host mount root {HOST_MOUNT_ROOT} to exist"
    data_root = HOST_MOUNT_ROOT / "em-docker-003-integration-data"
    if data_root.exists():
        shutil.rmtree(data_root)
    data_root.mkdir(parents=True)

    env = {
        **os.environ,
        "EXPERIMENT_DATA_PATH": str(data_root),
        "V2V_SIMULATION_REPOSITORY": str(SIM_REPO_HOST),
        "V2V_DOCKER_CONTAINER": "sumo-project",
        "V2V_DOCKER_DATA_PATH": "/workspace/em-docker-003-integration-data",
        "V2V_DOCKER_SIMULATION_PATH": "/tmp/v2v-platooning-simulation",
    }

    # Allow dirty simulation repo only for this read-only integration test (we never modify sim repo).
    overlay = tmp_path / "allow_dirty.yaml"
    overlay.write_text(yaml.safe_dump({"simulation": {"allow_dirty": True}}), encoding="utf-8")

    loaded_cfg = load_app_config([CONFIGS_DIR / "manager.yaml", overlay], environ=env)
    layout = StorageLayout.from_config(loaded_cfg.config.storage)
    layout.initialize()
    upgrade(layout.database_path)

    engine = create_sqlite_engine(layout.database_path)
    factory = session_factory(engine)
    uow_factory = lambda: UnitOfWork(factory)

    try:
        coordinator = RunCoordinator(
            loaded_config=loaded_cfg,
            layout=layout,
            runner=create_runner(loaded_cfg.config.execution),
            manager_repository=REPO_ROOT,
            unit_of_work=uow_factory,
            environ=env,
        )
        scn = load_scenario(CONFIGS_DIR / "scenarios" / "SCN-001.yaml")

        # 1. Dry-run + preflight against real container `sumo-project`.
        plan = coordinator.plan_run(
            scn,
            seed=0,
            environment_ref=CONFIGS_DIR / "environments" / "user-a.yaml.example",
            execution_profile_ref=CONFIGS_DIR / "execution-profiles" / "docker-headless.yaml.example",
            run_preflight=True,
            base_dir=REPO_ROOT,
        )
        assert plan.docker_container == "sumo-project"
        assert plan.gui_provider == "none"
        assert all(c.passed for c in plan.validation_results), f"Preflight failed: {plan.validation_results}"

        # 2. Real execution of SCN-001 inside `sumo-project`.
        result = coordinator.execute_with_plan(scn, plan)
    finally:
        engine.dispose()

    # 3. Verify real completion, cleanup, and stdout/stderr files.
    assert result.status is RunStatus.COMPLETED, f"Run failed: {result.failure_reason}"
    assert result.backend is BackendName.DOCKER
    assert result.return_code == 0
    assert result.process_cleanup is not None
    assert result.process_cleanup.status is CleanupStatus.VERIFIED
    assert result.stdout_path.is_file()
    assert result.stderr_path.is_file()

    run_dir = result.manifest_path.parent
    sim_dir = run_dir / "simulation"

    # 4. Verify raw simulation outputs (.sca, .vec, omnetpp.log, sumo.log).
    sca_files = list(sim_dir.glob("*.sca"))
    vec_files = list(sim_dir.glob("*.vec"))
    assert len(sca_files) >= 1, "Expected at least one .sca file from real SCN-001 run"
    assert len(vec_files) >= 1, "Expected at least one .vec file from real SCN-001 run"
    assert (sim_dir / "omnetpp.log").is_file()
    assert (sim_dir / "sumo.log").is_file()

    # 5. Verify BOTH manifests exist separately and Manager did NOT overwrite Simulation's manifest.
    manager_manifest = read_manifest(run_dir / "run_manifest.json")
    sim_manifest = json.loads((sim_dir / "run_manifest.json").read_text(encoding="utf-8"))
    assert manager_manifest.run_id == result.run_id
    assert manager_manifest.status is RunStatus.COMPLETED
    assert manager_manifest.integrity is not None
    assert manager_manifest.integrity.status is IntegrityStatus.VERIFIED
    assert manager_manifest.backend.details["container"] == "sumo-project"
    assert manager_manifest.backend.details["environment_profile_id"] == "user-a"
    assert manager_manifest.backend.details["execution_profile_id"] == "docker-headless"
    assert manager_manifest.backend.details["execution_plan_file"] == "execution_plan.json"
    assert sim_manifest["scenario_id"] == "SCN-001"
    assert sim_manifest["exit_status"] == 0
    assert (run_dir / "execution_plan.json").is_file()

    # 6. Verify SHA-256 artifact integrity.
    integrity_report = verify_run_directory(run_dir)
    assert integrity_report.ok, f"Integrity verification failed: {integrity_report.summary()}"
    assert len(integrity_report.verified) >= 6

    # 7. Verify Manager restart persistence with a brand-new SQLite engine.
    fresh_engine = create_sqlite_engine(layout.database_path)
    try:
        fresh_factory = session_factory(fresh_engine)
        with UnitOfWork(fresh_factory) as repo:
            persisted_run = repo.get_run(result.run_id)
            assert persisted_run is not None
            assert persisted_run.status == RunStatus.COMPLETED.value
            assert persisted_run.return_code == 0
            assert persisted_run.backend == BackendName.DOCKER.value
            assert persisted_run.integrity_status == IntegrityStatus.VERIFIED.value
            assert persisted_run.cleanup_status == CleanupStatus.VERIFIED.value
            artifacts = repo.artifacts_for_run(result.run_id)
            rel_paths = {a.relative_path for a in artifacts}
            assert "stdout.log" in rel_paths
            assert "stderr.log" in rel_paths
            assert "execution_plan.json" in rel_paths
            assert "simulation/run_manifest.json" in rel_paths
    finally:
        fresh_engine.dispose()

    print(f"\n[VERIFIED] run_id={result.run_id}")
    print(f"[VERIFIED] run_dir={run_dir}")
    print(f"[VERIFIED] database={layout.database_path}")
    print(f"[VERIFIED] artifacts={len(integrity_report.verified)} sca={len(sca_files)} vec={len(vec_files)}")
