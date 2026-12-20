"""Full manager lifecycle with a stand-in simulation (a small script in a temporary Git repo).

This verifies the experiment manager's software, not the simulation model.
"""

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
import yaml

from conftest import base_config, git
from v2v_experiment_manager.artifacts.index import verify_run_directory
from v2v_experiment_manager.cli.main import main
from v2v_experiment_manager.config.loader import load_app_config
from v2v_experiment_manager.contracts import registry
from v2v_experiment_manager.database import UnitOfWork, create_sqlite_engine, session_factory
from v2v_experiment_manager.database.migrations import upgrade
from v2v_experiment_manager.domain.enums import RunStatus
from v2v_experiment_manager.errors import ProvenanceError
from v2v_experiment_manager.eventlog.jsonl import read_events
from v2v_experiment_manager.manifest.writer import read_manifest
from v2v_experiment_manager.orchestration.coordinator import RunCoordinator
from v2v_experiment_manager.reporting.run_report import render_run_report
from v2v_experiment_manager.runner.local import LocalSubprocessRunner
from v2v_experiment_manager.scenario.loader import load_scenario
from v2v_experiment_manager.storage.layout import StorageLayout

STAND_IN = """\
import argparse, pathlib, sys
parser = argparse.ArgumentParser()
parser.add_argument("--seed", type=int)
parser.add_argument("--out")
parser.add_argument("--size", type=int)
parser.add_argument("--mode", default="ok")
args = parser.parse_args()
out = pathlib.Path(args.out)
assert not any(out.iterdir()), "output directory must be empty"
(out / "stand_in_output.txt").write_text(f"TEST DATA seed={args.seed} size={args.size}\\n")
# A manifest of the simulation's own must not collide with the manager's run_manifest.json.
(out / "run_manifest.json").write_text('{"written_by": "stand-in"}\\n')
print(f"stand-in ran with seed {args.seed}")
if args.mode == "fail":
    sys.exit(5)
if args.mode == "hang":
    import time; time.sleep(60)
"""


@pytest.fixture
def setup(tmp_path, make_repo, write_config):
    sim = make_repo("simulation", {"stand_in.py": STAND_IN})
    data = tmp_path / "data"
    config_path = write_config(base_config(
        data,
        simulation={"repository_path": str(sim)},
        execution={
            "command": [sys.executable, "stand_in.py", "--seed", "{seed}", "--out", "{output_dir}",
                        "--size", "{param:platoon_size}", "--mode", "{param:mode}"],
            "timeout_s": 5,
            "environment_allowlist": ["PATH"],
        },
        defaults={"parameters": {"platoon_size": 4, "mode": "ok"}, "seed": 1},
    ))
    scenario_path = tmp_path / "SCN-001.yaml"
    scenario_path.write_text(yaml.safe_dump({
        "scenario_id": "SCN-001", "name": "Lifecycle test", "configuration_version": "1",
        "parameters": {"platoon_size": 7},
    }))
    loaded = load_app_config([config_path], environ={})
    layout = StorageLayout.from_config(loaded.config.storage)
    layout.initialize()
    upgrade(layout.database_path)
    engine = create_sqlite_engine(layout.database_path)
    factory = session_factory(engine)
    coordinator = RunCoordinator(
        loaded_config=loaded, layout=layout, runner=LocalSubprocessRunner(terminate_grace_s=1),
        manager_repository=None, unit_of_work=lambda: UnitOfWork(factory), environ={"PATH": "/usr/bin:/bin"},
    )
    try:
        yield coordinator, load_scenario(scenario_path), sim, layout, config_path, scenario_path
    finally:
        engine.dispose()


def test_completed_run_is_fully_recorded(setup):
    coordinator, scenario, sim, layout, *_ = setup
    result = coordinator.execute(scenario, seed=42)
    assert result.status is RunStatus.COMPLETED

    run_dir = layout.experiments_dir / "SCN-001" / result.run_id
    manifest = read_manifest(run_dir / "run_manifest.json")
    registry.validate("run_manifest", json.loads((run_dir / "run_manifest.json").read_text()))
    assert manifest.status is RunStatus.COMPLETED and manifest.result == result
    assert manifest.seed == 42 and manifest.request.parameters["platoon_size"] == 7  # scenario overrides default
    assert "--seed" in manifest.request.argv and "42" in manifest.request.argv
    assert manifest.provenance.simulation.commit == git(sim, "rev-parse", "HEAD")
    assert manifest.provenance.simulation.dirty is False
    assert manifest.contracts.schema_sha256 == registry.schema_sha256()
    assert manifest.request.environment == {"PATH": "/usr/bin:/bin"}

    paths = {a.relative_path: a for a in manifest.artifacts}
    assert set(paths) == {"stdout.log", "stderr.log", "manager_events.jsonl", "simulation/stand_in_output.txt",
                          "simulation/run_manifest.json"}
    assert all(paths[p].role == "raw" for p in paths)
    assert (run_dir / "simulation" / "stand_in_output.txt").read_text() == "TEST DATA seed=42 size=7\n"
    assert (run_dir / "simulation" / "run_manifest.json").read_text() == '{"written_by": "stand-in"}\n'
    assert manifest.request.argv[manifest.request.argv.index("--out") + 1] == str(run_dir / "simulation")
    assert verify_run_directory(run_dir).ok

    events = list(read_events(run_dir / "manager_events.jsonl"))
    assert [e.event_type for e in events] == ["run.started", "run.finished"]
    assert all(e.simulation_time is None and e.wall_time is not None for e in events)

    with closing(sqlite3.connect(layout.database_path)) as connection:
        status, manifest_sha = connection.execute("SELECT status, manifest_sha256 FROM runs WHERE run_id=?", (result.run_id,)).fetchone()
        assert status == "completed" and len(manifest_sha) == 64
        assert connection.execute("SELECT count(*) FROM artifacts WHERE run_id=?", (result.run_id,)).fetchone()[0] == 5
        assert connection.execute("SELECT simulation_commit FROM environment_snapshots").fetchone()[0] == manifest.provenance.simulation.commit

    report = render_run_report(run_dir)
    assert "Status: **completed**" in report and "OK: verified=5" in report


def test_failed_and_timed_out_runs_remain_traceable(setup):
    coordinator, scenario, _, layout, *_ = setup
    failed = coordinator.execute(scenario, overrides={"mode": "fail"})
    timed_out = coordinator.execute(scenario, overrides={"mode": "hang"})
    assert failed.status is RunStatus.FAILED and failed.return_code == 5
    assert timed_out.status is RunStatus.TIMED_OUT
    for result in (failed, timed_out):
        run_dir = layout.experiments_dir / "SCN-001" / result.run_id
        assert read_manifest(run_dir / "run_manifest.json").status is result.status
        assert verify_run_directory(run_dir).ok
    with closing(sqlite3.connect(layout.database_path)) as connection:
        rows = dict(connection.execute("SELECT run_id, status FROM runs").fetchall())
    assert rows == {failed.run_id: "failed", timed_out.run_id: "timed_out"}


def _only_run(layout):
    (run_dir,) = (layout.experiments_dir / "SCN-001").iterdir()
    with closing(sqlite3.connect(layout.database_path)) as connection:
        row = connection.execute("SELECT status, failure_reason, return_code FROM runs").fetchone()
    return read_manifest(run_dir / "run_manifest.json"), row


def test_unexpected_runner_exception_leaves_a_failed_record(setup, monkeypatch):
    """Regression: the run stayed 'running' in the manifest and the database forever."""
    coordinator, scenario, _, layout, *_ = setup

    def crash(spec):
        raise OSError("backend crashed")

    monkeypatch.setattr(coordinator.runner, "execute", crash)
    with pytest.raises(OSError, match="backend crashed"):  # not swallowed
        coordinator.execute(scenario)
    manifest, (status, reason, return_code) = _only_run(layout)
    assert manifest.status is RunStatus.FAILED and status == "failed" and return_code is None
    assert "OSError: backend crashed" in manifest.failure_reason and reason == manifest.failure_reason


def test_failure_after_execution_is_not_reported_as_completed(setup, monkeypatch):
    import v2v_experiment_manager.orchestration.coordinator as coordinator_module

    coordinator, scenario, _, layout, *_ = setup

    def unreadable(*args, **kwargs):
        raise PermissionError("cannot read output")

    monkeypatch.setattr(coordinator_module, "index_run_directory", unreadable)
    with pytest.raises(PermissionError):
        coordinator.execute(scenario)
    manifest, (status, reason, return_code) = _only_run(layout)
    assert manifest.status is RunStatus.FAILED and status == "failed"
    assert return_code == 0 and manifest.result.return_code == 0  # the process facts are kept
    assert "PermissionError: cannot read output" in reason


def test_interrupt_during_finalization_is_recorded_as_interrupted(setup, monkeypatch):
    import v2v_experiment_manager.orchestration.coordinator as coordinator_module

    coordinator, scenario, _, layout, *_ = setup

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(coordinator_module, "write_integrity_manifest", interrupted)
    with pytest.raises(KeyboardInterrupt):
        coordinator.execute(scenario)
    manifest, (status, _, _) = _only_run(layout)
    assert manifest.status is RunStatus.INTERRUPTED and status == "interrupted"


def test_dirty_simulation_repository_blocks_run(setup):
    coordinator, scenario, sim, layout, *_ = setup
    (sim / "stand_in.py").write_text("# modified\n")
    with pytest.raises(ProvenanceError, match="uncommitted change"):
        coordinator.execute(scenario)
    assert not (layout.experiments_dir / "SCN-001").exists()  # nothing was created


def test_cli_lifecycle(setup, tmp_path, capsys, monkeypatch):
    _, _, _, layout, config_path, scenario_path = setup
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    cfg = ["--config", str(config_path)]
    assert main([*cfg, "config", "validate"]) == 0
    assert main([*cfg, "db", "status"]) == 0
    assert main([*cfg, "scenario", "validate", str(scenario_path)]) == 0
    capsys.readouterr()
    assert main([*cfg, "run", str(scenario_path), "--seed", "3", "--param", "platoon_size=10"]) == 0
    result = json.loads(capsys.readouterr().out)
    run_dir = layout.experiments_dir / "SCN-001" / result["run_id"]
    assert (run_dir / "simulation" / "stand_in_output.txt").read_text() == "TEST DATA seed=3 size=10\n"
    assert main([*cfg, "artifacts", "verify", str(run_dir)]) == 0
    assert main([*cfg, "report", "run", str(run_dir)]) == 0
    assert main([*cfg, "archive", "run", str(run_dir)]) == 0
    assert main([*cfg, "db", "backup"]) == 0
    assert main([*cfg, "run", str(scenario_path), "--param", "mode=fail"]) == 1
    (run_dir / "simulation" / "stand_in_output.txt").write_text("tampered")
    assert main([*cfg, "artifacts", "verify", str(run_dir)]) == 1
    assert main([*cfg, "run", str(tmp_path / "missing.yaml")]) == 2
    err = capsys.readouterr().err
    assert "configuration file not found" in err


def test_cli_disposes_every_database_engine(setup, monkeypatch, capsys):
    """Regression: the CLI created an engine per invocation and never disposed it.

    Checked directly (not through ResourceWarning), because CPython 3.12's sqlite3 does not
    warn about unclosed connections; 3.13+ does.
    """
    import v2v_experiment_manager.database as database

    _, _, _, _, config_path, scenario_path = setup
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    created, disposed = [], []
    original = database.create_sqlite_engine

    def recording_engine(path):
        engine = original(path)
        created.append(engine)
        dispose = engine.dispose
        monkeypatch.setattr(engine, "dispose", lambda *a, **k: (disposed.append(engine), dispose(*a, **k))[1])
        return engine

    monkeypatch.setattr(database, "create_sqlite_engine", recording_engine)
    cfg = ["--config", str(config_path)]
    assert main([*cfg, "run", str(scenario_path)]) == 0
    assert main([*cfg, "run", str(scenario_path), "--param", "mode=fail"]) == 1
    capsys.readouterr()
    assert len(created) == 2 and disposed == created


def test_cli_rejects_unconfigured_command(tmp_path, write_config, capsys):
    path = write_config(base_config(tmp_path / "data"))
    scenario = tmp_path / "s.yaml"
    scenario.write_text(yaml.safe_dump({"scenario_id": "S1", "name": "n", "configuration_version": "1"}))
    assert main(["--config", str(path), "run", str(scenario), "--no-db"]) == 2
    assert "execution.command is not configured" in capsys.readouterr().err
