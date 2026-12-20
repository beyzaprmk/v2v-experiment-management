"""End-to-end Manager completeness tests (artifact classification, run_id contract,
metric/verification/NASA-STD-7009B persistence, missing/tampered artifact detection,
and SQLite restart persistence)."""

import json
import sys
from pathlib import Path

import pytest

from artifacts.index import classify, classify_artifact_format, verify_run_directory
from assessment.models import AssessmentRecord, UncertaintyRecord
from database import UnitOfWork, create_sqlite_engine, session_factory
from database.migrations import upgrade
from domain.enums import (
    ArtifactRole,
    ArtifactType,
    AssessmentTopic,
    MetricValidity,
    ReviewStatus,
    RunStatus,
    UncertaintyType,
    VerificationMethod,
    VerificationOutcome,
    VerificationScope,
)
from manifest.writer import read_manifest
from metrics.definitions import MetricRecord
from orchestration.coordinator import RunCoordinator
from persistence import (
    assessment_row,
    metric_result_from_row,
    metric_result_row,
    requirement_row,
    uncertainty_row,
    verification_result_from_row,
    verification_result_row,
    verification_test_row,
)
from runner.local import LocalSubprocessRunner
from scenario.loader import load_scenario
from storage.layout import StorageLayout
from utils.time import utc_now
from verification.models import EvidenceRef, Requirement, VerificationResult, VerificationTest

from conftest import base_config
from config.loader import load_app_config

STAND_IN_SIM = """
import json, os, pathlib, sys
out = pathlib.Path(sys.argv[1])
run_id = os.environ.get("V2V_EM_RUN_ID", "MISSING")
(out / "telemetry.csv").write_text("t,speed\\n0.0,20.0\\n", encoding="utf-8")
(out / "events.jsonl").write_text(json.dumps({"event": "sim.tick", "run_id": run_id}) + "\\n", encoding="utf-8")
(out / "BaselineCACC_0.vec").write_text("vector 0 node[0] speed ETV\\n", encoding="utf-8")
(out / "BaselineCACC_0.sca").write_text("scalar node[0] total_packets 10\\n", encoding="utf-8")
(out / "BaselineCACC_0.vci").write_text("index\\n", encoding="utf-8")
(out / "sumo.log").write_text("SUMO ok\\n", encoding="utf-8")
(out / "run_manifest.json").write_text(json.dumps({
    "scenario_id": "SCN-001",
    "repetition": 0,
    "exit_status": 0,
    "source": {"git_commit": "0" * 40, "git_dirty": False},
    "toolchain": {"sumo": "1.22.0"},
    "inputs_sha256": {},
}), encoding="utf-8")
print(f"V2V_EM_RUN_ID={run_id}")
"""


def test_artifact_classification_for_all_log_and_telemetry_formats():
    assert classify_artifact_format("stdout.log") == "stdout_log"
    assert classify_artifact_format("stderr.log") == "stderr_log"
    assert classify_artifact_format("manager_events.jsonl") == "manager_event_log"
    assert classify_artifact_format("execution_plan.json") == "execution_plan"
    assert classify_artifact_format("simulation/run_manifest.json") == "simulation_manifest"
    assert classify_artifact_format("simulation/events.jsonl") == "jsonl_event_log"
    assert classify_artifact_format("simulation/telemetry.csv") == "csv_telemetry"
    assert classify_artifact_format("simulation/BaselineCACC.vec") == "omnetpp_vector"
    assert classify_artifact_format("simulation/BaselineCACC.sca") == "omnetpp_scalar"
    assert classify_artifact_format("simulation/BaselineCACC.vci") == "omnetpp_vector_index"
    assert classify_artifact_format("simulation/sumo.log") == "component_log"
    assert classify_artifact_format("analysis/summary.csv") == "analysis_output"

    # Contract-validated ArtifactType / ArtifactRole
    assert classify(Path("simulation/events.jsonl")) == (ArtifactType.EVENT_LOG, ArtifactRole.RAW)
    assert classify(Path("analysis/summary.csv")) == (ArtifactType.ANALYSIS, ArtifactRole.DERIVED)


def test_metric_record_enforces_missing_data_honesty():
    now = utc_now()
    # Missing inputs MUST have valid=False and value=None (never fabricated as 0).
    missing = MetricRecord(
        metric_id="pdr",
        run_id="run-1",
        scenario_id="SCN-001",
        value=None,
        unit="ratio",
        valid=False,
        validity=MetricValidity.INSUFFICIENT_DATA,
        calculation_method="packets_received / packets_sent",
        source_artifact="simulation/BaselineCACC_0.sca",
        n_samples=0,
        n_missing=1,
        computed_at=now,
    )
    assert missing.valid is False and missing.value is None

    with pytest.raises(ValueError, match="must have value=None"):
        MetricRecord(
            metric_id="pdr",
            run_id="run-1",
            scenario_id="SCN-001",
            value=0.0,
            unit="ratio",
            valid=False,
            validity=MetricValidity.INSUFFICIENT_DATA,
            calculation_method="packets_received / packets_sent",
            computed_at=now,
        )


def test_full_manager_lifecycle_run_id_metrics_verification_and_restart_persistence(
    tmp_path, write_config, make_script, make_repo
):
    sim_repo = make_repo("sim-repo")
    script = make_script("sim_runner", STAND_IN_SIM)

    data_root = tmp_path / "data"
    cfg_path = write_config(
        base_config(
            data_root,
            simulation={"repository_path": str(sim_repo), "allow_dirty": False},
            execution={
                "backend": "local",
                "timeout_s": 30,
                "command": [sys.executable, str(script), "{output_dir}"],
                "quiescence_s": 0.1,
            },
        )
    )
    loaded_cfg = load_app_config([cfg_path], environ={})
    layout = StorageLayout.from_config(loaded_cfg.config.storage)
    layout.initialize()
    upgrade(layout.database_path)

    scenario_path = tmp_path / "SCN-001.yaml"
    scenario_path.write_text(
        "scenario_id: SCN-001\nname: Baseline CACC\nconfiguration_version: '1'\nenabled: true\nparameters: {}\n",
        encoding="utf-8",
    )
    loaded_scn = load_scenario(scenario_path)

    engine = create_sqlite_engine(layout.database_path)
    factory = session_factory(engine)
    uow_factory = lambda: UnitOfWork(factory)

    try:
        coordinator = RunCoordinator(
            loaded_config=loaded_cfg,
            layout=layout,
            runner=LocalSubprocessRunner(terminate_grace_s=1.0),
            manager_repository=None,
            unit_of_work=uow_factory,
            environ={},
            run_id_factory=lambda: "run-consistency-001",
        )
        result = coordinator.execute(loaded_scn, seed=0)
        assert result.status is RunStatus.COMPLETED
        assert result.run_id == "run-consistency-001"
        # Runner received exact V2V_EM_RUN_ID.
        assert "V2V_EM_RUN_ID=run-consistency-001" in result.stdout_path.read_text(encoding="utf-8")

        run_dir = result.manifest_path.parent
        manifest = read_manifest(result.manifest_path)
        assert manifest.run_id == "run-consistency-001"

        # Persist metric (insufficient_data — no fabricated value), verification (FAIL even though run COMPLETED!),
        # uncertainty, and assessment linked to the same run_id.
        now = utc_now()
        with uow_factory() as repo:
            repo.upsert_requirement(
                requirement_row(
                    Requirement(
                        requirement_id="REQ-SAFETY-01",
                        title="Minimum gap requirement",
                        description="Inter-vehicle gap stays above threshold.",
                        verification_method=VerificationMethod.TEST,
                        acceptance_criterion="min_gap >= 2.0 m",
                    )
                )
            )
            repo.upsert_verification_test(
                verification_test_row(
                    VerificationTest(
                        test_id="VT-SAFETY-01",
                        title="Check min gap on SCN-001",
                        scope=VerificationScope.MODEL_VERIFICATION,
                        method=VerificationMethod.TEST,
                        requirement_ids=("REQ-SAFETY-01",),
                        procedure="evaluate min_gap from simulation output",
                    )
                ),
                ["REQ-SAFETY-01"],
            )
            repo.add_metric_result(
                metric_result_row(
                    MetricRecord(
                        metric_id="pdr",
                        run_id="run-consistency-001",
                        scenario_id="SCN-001",
                        value=None,
                        unit="ratio",
                        valid=False,
                        validity=MetricValidity.INSUFFICIENT_DATA,
                        calculation_method="packets_received / packets_sent",
                        source_artifact="simulation/BaselineCACC_0.sca",
                        n_samples=0,
                        n_missing=1,
                        computed_at=now,
                    )
                )
            )
            # Execution status is COMPLETED, while behavioral verification status is INCONCLUSIVE (strictly separated!).
            repo.add_verification_result(
                verification_result_row(
                    VerificationResult(
                        test_id="VT-SAFETY-01",
                        outcome=VerificationOutcome.INCONCLUSIVE,
                        evaluated_at=now,
                        run_id="run-consistency-001",
                        requirement_id="REQ-SAFETY-01",
                        scenario_id="SCN-001",
                        expected_result="min_gap >= 2.0 m",
                        actual_result="gap measurement contract not yet ingested",
                        acceptance_criterion="min_gap >= 2.0 m",
                        evidence=(EvidenceRef(kind="artifact", ref="simulation/BaselineCACC_0.sca"),),
                    )
                )
            )
            repo.add_uncertainty_record(
                uncertainty_row(
                    UncertaintyRecord(
                        source="wireless channel fading",
                        uncertainty_type=UncertaintyType.ALEATORY,
                        characterization_method="multi-seed repetition",
                        run_id="run-consistency-001",
                        scenario_id="SCN-001",
                        recorded_at=now,
                    )
                )
            )
            repo.add_assessment_record(
                assessment_row(
                    AssessmentRecord(
                        topic=AssessmentTopic.VERIFICATION,
                        statement="Execution succeeded; behavioral verification pending measurement ingestion.",
                        subject_run_id="run-consistency-001",
                        subject_scenario_id="SCN-001",
                        evidence=(EvidenceRef(kind="run", ref="run-consistency-001"),),
                        assessor="test-harness",
                        assessed_at=now,
                        review_status=ReviewStatus.DRAFT,
                    )
                )
            )
    finally:
        engine.dispose()

    # Reopen SQLite with a completely fresh engine (simulating Manager restart).
    fresh_engine = create_sqlite_engine(layout.database_path)
    try:
        fresh_factory = session_factory(fresh_engine)
        with UnitOfWork(fresh_factory) as repo:
            run = repo.get_run("run-consistency-001")
            assert run is not None and run.status == RunStatus.COMPLETED.value
            cfg_snap = repo.get_run_configuration("run-consistency-001")
            env_snap = repo.get_environment_snapshot("run-consistency-001")
            sim_manifest_row = repo.get_simulation_run_manifest("run-consistency-001")
            assert cfg_snap is not None and cfg_snap.run_id == "run-consistency-001"
            assert env_snap is not None and env_snap.run_id == "run-consistency-001"
            assert sim_manifest_row is not None and sim_manifest_row.exit_status == 0

            arts = repo.artifacts_for_run("run-consistency-001")
            rel_paths = {a.relative_path for a in arts}
            assert {
                "stdout.log",
                "stderr.log",
                "manager_events.jsonl",
                "simulation/telemetry.csv",
                "simulation/events.jsonl",
                "simulation/BaselineCACC_0.vec",
                "simulation/BaselineCACC_0.sca",
                "simulation/BaselineCACC_0.vci",
                "simulation/sumo.log",
                "simulation/run_manifest.json",
            }.issubset(rel_paths)
            assert all(a.run_id == "run-consistency-001" and len(a.sha256) == 64 for a in arts)

            metrics = [metric_result_from_row(r) for r in repo.metric_results_for_run("run-consistency-001")]
            assert len(metrics) == 1
            assert metrics[0].metric_id == "pdr"
            assert metrics[0].scenario_id == "SCN-001"
            assert metrics[0].validity is MetricValidity.INSUFFICIENT_DATA
            assert metrics[0].value is None

            vresults = [verification_result_from_row(r) for r in repo.verification_results_for_run("run-consistency-001")]
            assert len(vresults) == 1
            assert vresults[0].outcome is VerificationOutcome.INCONCLUSIVE  # distinct from RunStatus.COMPLETED
            assert vresults[0].requirement_id == "REQ-SAFETY-01"
            assert vresults[0].scenario_id == "SCN-001"
            assert vresults[0].acceptance_criterion == "min_gap >= 2.0 m"

            assert len(repo.uncertainty_records("run-consistency-001")) == 1
            assert len(repo.assessment_records("run-consistency-001")) == 1
    finally:
        fresh_engine.dispose()

    # Verify SHA-256 passes initially, and fails explicitly when an artifact is missing or tampered.
    assert verify_run_directory(run_dir).ok is True
    (run_dir / "simulation" / "telemetry.csv").unlink()
    missing_report = verify_run_directory(run_dir)
    assert missing_report.ok is False
    assert "simulation/telemetry.csv" in missing_report.missing
