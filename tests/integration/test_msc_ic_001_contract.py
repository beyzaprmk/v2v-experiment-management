"""Universal Manager-Simulation Execution Contract (MSC-IC-001 v1.0.0) tests.

Covers all 14 required checks:
1. Execution request construction
2. JSON Schema validation
3. Run ID consistency
4. Container-visible request path
5. Output directory mapping
6. Different scenario parameters using the same schema
7. Different scenario evidence requirements
8. Missing simulation manifest through RunCoordinator._finalize()
9. Required vs optional artifact & telemetry group behavior
10. JSONL/CSV validation through actual finalization
11. Legacy manifest required-artifact checking
12. Docker command construction with --request
13. Two representative declarative scenarios (SCN-001 and SCN-002)
14. Absence of scenario-specific branches in generic Manager execution code
"""

import json
import sys
from pathlib import Path

import yaml

from artifacts.hashing import sha256_file
from config.loader import load_app_config
from config.models import DockerConfig
from config.resolver import ConfigurationResolver, ExecutionPlanBuilder
from conftest import base_config
from contracts.integration import (
    INTEGRATION_CONTRACT_ID,
    INTEGRATION_CONTRACT_VERSION,
    INTEGRATION_SCHEMAS,
    TELEMETRY_CSV_COLUMNS,
    build_execution_request,
    load_integration_schema,
    validate_integration_document,
    validate_run_evidence,
    validate_simulation_manifest,
    validate_telemetry_csv_header,
    validate_telemetry_jsonl,
)
from database import UnitOfWork, create_sqlite_engine, session_factory
from database.migrations import upgrade
from domain.enums import RunStatus
from orchestration.coordinator import RunCoordinator
from runner.docker import DockerExecRunner
from runner.local import LocalSubprocessRunner
from scenario.loader import load_scenario
from storage.layout import StorageLayout

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIGS_DIR = REPO_ROOT / "configs"


def _write_sim_manifest(run_dir: Path, doc: dict) -> Path:
    sim_dir = run_dir / "simulation"
    sim_dir.mkdir(parents=True, exist_ok=True)
    path = sim_dir / "run_manifest.json"
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def _valid_manifest(run_dir: Path, *, run_id: str = "run-20261220T182029Z-fd3cff41", scenario_id: str = "SCN-001") -> dict:
    telem_dir = run_dir / "telemetry"
    telem_dir.mkdir(parents=True, exist_ok=True)
    csv_file = telem_dir / "vehicle_telemetry.csv"
    csv_file.write_text(",".join(TELEMETRY_CSV_COLUMNS) + "\n", encoding="utf-8")
    return {
        "contract_version": INTEGRATION_CONTRACT_VERSION,
        "run_id": run_id,
        "scenario_id": scenario_id,
        "simulation_status": "completed",
        "started_at": "2026-12-20T18:20:29Z",
        "completed_at": "2026-12-20T18:20:34Z",
        "seed": 0,
        "simulation_environment": {
            "sumo_version": "1.22.0",
            "omnetpp_version": "6.2.0",
            "veins_version": "5.3.1",
            "plexe_version": "3.2",
        },
        "configuration": {},
        "artifacts": [
            {
                "artifact_id": "artifact-telemetry-001",
                "path": "telemetry/vehicle_telemetry.csv",
                "artifact_type": "telemetry",
                "format": "csv",
                "size_bytes": csv_file.stat().st_size,
                "sha256": sha256_file(csv_file),
                "status": "complete",
                "schema_version": "1.0.0",
            }
        ],
        "warnings": [],
        "errors": [],
    }


def test_all_msc_ic_001_schemas_load_and_validate():
    for name in INTEGRATION_SCHEMAS:
        schema = load_integration_schema(name)
        assert schema["x-contract-id"] == INTEGRATION_CONTRACT_ID
        assert schema["x-contract-version"] == INTEGRATION_CONTRACT_VERSION


def test_universal_execution_request_construction_and_major_version_rejection():
    req = build_execution_request(
        run_id="run-20261220T182029Z-fd3cff41",
        scenario_id="SCN-001",
        seed=0,
        execution_mode="none",
        ini_file="omnetpp/simulations/baseline_cacc/omnetpp.ini",
        config_name="BaselineCACC",
        parameters={"platoon_size": 8},
        output_dir="/workspace/experiment-data/experiments/SCN-001/run-20261220T182029Z-fd3cff41/simulation",
        required_artifact_types=("omnetpp_vector", "omnetpp_scalar"),
        required_telemetry_groups=(),
        optional_telemetry_groups=("vehicle_state",),
    )
    assert req["contract_id"] == "MSC-IC-001"
    assert req["execution_mode"] == "headless"
    assert req["simulation"]["config_name"] == "BaselineCACC"
    assert validate_integration_document("execution_request", req) == []

    bad_major = {**req, "contract_version": "2.0.0"}
    errors = validate_integration_document("execution_request", bad_major)
    assert any("unsupported integration contract major version" in e for e in errors)


def test_two_declarative_scenarios_use_same_universal_schema_and_docker_command(tmp_path):
    data_root = tmp_path / "data"
    env = {
        "EXPERIMENT_DATA_PATH": str(data_root),
        "V2V_DOCKER_CONTAINER": "sumo-project",
        "V2V_DOCKER_DATA_PATH": "/mnt/custom-data",
        "V2V_DOCKER_SIMULATION_PATH": "/tmp/v2v-platooning-simulation",
    }
    loaded_cfg = load_app_config([CONFIGS_DIR / "manager.yaml"], environ=env)
    resolver = ConfigurationResolver(loaded_cfg, base_dir=REPO_ROOT, environ=env)
    builder = ExecutionPlanBuilder(resolver)

    scn1 = load_scenario(CONFIGS_DIR / "scenarios" / "SCN-001.yaml")
    scn2_path = tmp_path / "SCN-002.yaml"
    scn2_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1.0.0",
                "scenario_id": "SCN-002",
                "name": "Leader Braking",
                "configuration_version": "1",
                "enabled": True,
                "execution_profile": "docker-headless",
                "simulation": {
                    "ini_file": "omnetpp/simulations/cacc_leader_maneuvers/omnetpp.ini",
                    "config_name": "BrakingCACC",
                },
                "parameters": {"deceleration_mps2": -4.0, "platoon_size": 6},
                "evidence": {
                    "required_artifact_types": ["omnetpp_vector", "omnetpp_scalar", "telemetry"],
                    "required_telemetry_groups": ["vehicle_state", "safety"],
                    "optional_telemetry_groups": ["actuator"],
                },
            }
        ),
        encoding="utf-8",
    )
    scn2 = load_scenario(scn2_path)

    # Profile invoking the universal --request entrypoint.
    prof_path = tmp_path / "universal-headless.yaml"
    prof_path.write_text(
        yaml.safe_dump(
            {
                "id": "universal-headless",
                "schema_version": "1.0.0",
                "backend": "docker",
                "gui_mode": "none",
                "working_directory": "{install:simulation_repo}",
                "command": {"executable": "./scripts/run.sh", "arguments": ["--request", "{execution_request}"]},
            }
        ),
        encoding="utf-8",
    )

    plan1 = builder.build(
        scn1,
        run_id="run-scn1",
        host_output_directory=data_root / "experiments" / "SCN-001" / "run-scn1",
        seed=0,
        environment_ref=CONFIGS_DIR / "environments" / "user-a.yaml.example",
        execution_profile_ref=prof_path,
    )
    plan2 = builder.build(
        scn2,
        run_id="run-scn2",
        host_output_directory=data_root / "experiments" / "SCN-002" / "run-scn2",
        seed=5,
        environment_ref=CONFIGS_DIR / "environments" / "user-a.yaml.example",
        execution_profile_ref=prof_path,
    )

    # Both use the exact same entrypoint and universal schema, with distinct declarative data.
    assert plan1.final_executable == plan2.final_executable == "./scripts/run.sh"
    assert plan1.execution_request_path == "/mnt/custom-data/experiments/SCN-001/run-scn1/execution_request.json"
    assert plan2.execution_request_path == "/mnt/custom-data/experiments/SCN-002/run-scn2/execution_request.json"
    assert plan1.final_arguments == ("--request", plan1.execution_request_path)
    assert plan2.final_arguments == ("--request", plan2.execution_request_path)
    assert plan1.execution_request["simulation"]["config_name"] == "BaselineCACC"
    assert plan2.execution_request["simulation"]["config_name"] == "BrakingCACC"
    assert plan2.execution_request["simulation"]["parameters"] == {"deceleration_mps2": -4.0, "platoon_size": 6}
    assert plan2.execution_request["evidence"]["required_telemetry_groups"] == ["vehicle_state", "safety"]
    assert validate_integration_document("execution_request", plan1.execution_request) == []
    assert validate_integration_document("execution_request", plan2.execution_request) == []

    # Verify Docker command construction carries V2V_EM_RUN_ID == request.run_id and --request path.
    docker_runner = DockerExecRunner(
        DockerConfig(
            executable="docker",
            container="sumo-project",
            path_mappings=plan2.docker_path_mappings,
        )
    )
    docker_argv = docker_runner.build_plan_argv(plan2)
    assert f"V2V_EM_RUN_ID={plan2.run_id}" in docker_argv
    assert "--request /mnt/custom-data/experiments/SCN-002/run-scn2/execution_request.json" in docker_argv[-1]


def test_telemetry_jsonl_and_group_csv_validation(tmp_path):
    jsonl = tmp_path / "events.jsonl"
    jsonl.write_text(
        json.dumps(
            {
                "event_id": "event-000001",
                "run_id": "run-1",
                "scenario_id": "SCN-001",
                "simulation_time": 12.5,
                "event_time_utc": "2026-12-20T18:20:30.000Z",
                "component": "CACC",
                "event_type": "controller_update",
                "vehicle_id": "veh-01",
                "payload": {"desired_gap_m": 10.0, "actual_gap_m": 10.4},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert validate_telemetry_jsonl(jsonl, expected_run_id="run-1", expected_scenario_id="SCN-001") == []
    mismatch = validate_telemetry_jsonl(jsonl, expected_run_id="run-OTHER", expected_scenario_id="SCN-001")
    assert any(i.code == "run_id_mismatch" for i in mismatch)

    # CSV with vehicle_state group ONLY: passes when vehicle_state is required & actuator is optional (warning only).
    csv_partial = tmp_path / "vehicle_telemetry.csv"
    csv_partial.write_text("run_id,simulation_time,vehicle_id,x,y,speed,acceleration,lane,actual_gap\n", encoding="utf-8")
    issues = validate_telemetry_csv_header(csv_partial, required_groups=("vehicle_state",), optional_groups=("actuator",))
    assert not any(i.severity == "error" for i in issues)
    assert any(i.code == "optional_telemetry_group_missing" and i.severity == "warning" for i in issues)

    # Same CSV FAILS when safety group is required.
    req_issues = validate_telemetry_csv_header(csv_partial, required_groups=("safety",))
    assert any(i.code == "required_telemetry_group_missing" and i.severity == "error" for i in req_issues)


def test_simulation_manifest_valid_legacy_and_all_failure_modes(tmp_path):
    run_ok = tmp_path / "run_ok"
    _write_sim_manifest(run_ok, _valid_manifest(run_ok))
    report = validate_simulation_manifest(
        run_ok,
        expected_run_id="run-20261220T182029Z-fd3cff41",
        expected_scenario_id="SCN-001",
        required_artifact_types=("telemetry",),
    )
    assert report.ok is True and report.issues == []

    # Legacy manifest STILL enforces required_artifact_types (never bypasses integrity!).
    run_legacy = tmp_path / "run_legacy"
    _write_sim_manifest(run_legacy, {"scenario_id": "SCN-001", "exit_status": 0})
    (run_legacy / "simulation" / "out.sca").write_text("scalar\n", encoding="utf-8")
    r_legacy_ok = validate_simulation_manifest(
        run_legacy, expected_run_id="r1", expected_scenario_id="SCN-001", required_artifact_types=("omnetpp_scalar",)
    )
    assert r_legacy_ok.is_legacy is True and r_legacy_ok.ok is True
    r_legacy_fail = validate_simulation_manifest(
        run_legacy, expected_run_id="r1", expected_scenario_id="SCN-001", required_artifact_types=("omnetpp_vector",)
    )
    assert r_legacy_fail.ok is False
    assert any(i.code == "required_artifact_missing" for i in r_legacy_fail.issues)


def test_finalization_persists_execution_request_and_runs_evidence_validation(
    tmp_path, write_config, make_script, make_repo
):
    """End-to-end RunCoordinator test: persists execution_request.json, passes --request,
    and invokes manifest + JSONL + CSV validation during _finalize() (including missing manifest)."""
    sim_repo = make_repo("sim-req-repo")
    # Stand-in reads --request <path>, verifies run_id == V2V_EM_RUN_ID, writes bad JSONL + missing manifest!
    stand_in = make_script(
        "req_runner",
        """
        import json, os, pathlib, sys
        assert sys.argv[1] == "--request"
        req = json.loads(pathlib.Path(sys.argv[2]).read_text())
        assert req["run_id"] == os.environ["V2V_EM_RUN_ID"]
        out = pathlib.Path(req["output_dir"])
        # Intentionally omit simulation/run_manifest.json and emit a mismatched run_id JSONL event.
        (out / "events.jsonl").write_text(json.dumps({
            "event_id": "e1",
            "run_id": "wrong-run-id",
            "scenario_id": req["scenario_id"],
            "simulation_time": 1.0,
            "event_time_utc": "2026-12-20T18:20:30Z",
            "component": "CACC",
            "event_type": "tick",
            "vehicle_id": None,
            "payload": {},
        }) + "\\n")
        """,
    )
    data_root = tmp_path / "data"
    cfg_path = write_config(
        base_config(
            data_root,
            simulation={"repository_path": str(sim_repo), "allow_dirty": False},
            execution={
                "backend": "local",
                "timeout_s": 30,
                "command": [sys.executable, str(stand_in), "--request", "{execution_request}"],
                "quiescence_s": 0.1,
            },
        )
    )
    loaded_cfg = load_app_config([cfg_path], environ={})
    layout = StorageLayout.from_config(loaded_cfg.config.storage)
    layout.initialize()
    upgrade(layout.database_path)

    scn_file = tmp_path / "SCN-REQ.yaml"
    scn_file.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1.0.0",
                "scenario_id": "SCN-REQ",
                "name": "Universal Request Test",
                "configuration_version": "1",
                "enabled": True,
                "simulation": {
                    "ini_file": "omnetpp/simulations/baseline_cacc/omnetpp.ini",
                    "config_name": "BaselineCACC",
                },
                "parameters": {"seed_note": "ok"},
                "evidence": {
                    "required_artifact_types": ["omnetpp_scalar"],
                    "required_telemetry_groups": ["vehicle_state"],
                    "optional_telemetry_groups": ["safety"],
                },
            }
        ),
        encoding="utf-8",
    )

    engine = create_sqlite_engine(layout.database_path)
    try:
        uow = lambda: UnitOfWork(session_factory(engine))
        coordinator = RunCoordinator(
            loaded_config=loaded_cfg,
            layout=layout,
            runner=LocalSubprocessRunner(terminate_grace_s=1.0),
            manager_repository=None,
            unit_of_work=uow,
            environ={},
            run_id_factory=lambda: "run-req-e2e-001",
        )
        result = coordinator.execute(load_scenario(scn_file), seed=0)
        assert result.status is RunStatus.COMPLETED
        run_dir = result.manifest_path.parent
        assert (run_dir / "execution_request.json").is_file()
        persisted_req = json.loads((run_dir / "execution_request.json").read_text(encoding="utf-8"))
        assert persisted_req["run_id"] == "run-req-e2e-001"
        assert validate_integration_document("execution_request", persisted_req) == []

        with uow() as repo:
            messages = repo.execution_messages("run-req-e2e-001")
            msg_texts = [m.message for m in messages]
            assert any("[manifest_missing]" in t for t in msg_texts)
            assert any("[required_artifact_missing]" in t for t in msg_texts)
            assert any("[required_telemetry_group_missing]" in t for t in msg_texts)
            assert any("[optional_telemetry_group_missing]" in t for t in msg_texts)
            assert any("[run_id_mismatch]" in t for t in msg_texts)
    finally:
        engine.dispose()


def test_generic_execution_code_contains_no_scenario_specific_branches():
    for rel in ("src/orchestration/coordinator.py", "src/runner/docker.py", "src/config/resolver.py"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "SCN-001" not in text
        assert "BaselineCACC" not in text
        assert "BrakingCACC" not in text
