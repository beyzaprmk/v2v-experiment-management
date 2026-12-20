import json
import os

import pytest

from config.loader import load_app_config
from errors import StorageError
from storage.atomic import atomic_write_bytes, atomic_write_json, atomic_write_text
from storage.layout import StorageLayout


@pytest.fixture
def layout(write_config):
    layout = StorageLayout.from_config(load_app_config([write_config()], environ={}).config.storage)
    layout.initialize()
    return layout


def test_initialize_creates_all_directories_idempotently(layout):
    for directory in layout.directories:
        assert directory.is_dir()
    layout.initialize()


def test_initialize_rejects_file_in_place_of_directory(write_config, tmp_path):
    layout = StorageLayout.from_config(load_app_config([write_config()], environ={}).config.storage)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "backups").write_text("not a dir")
    with pytest.raises(StorageError, match="not a directory"):
        layout.initialize()


def test_run_directory_structure_and_no_reuse(layout):
    paths = layout.create_run_directory("SCN-001", "run-1")
    assert paths.root == layout.experiments_dir / "SCN-001" / "run-1"
    assert paths.analysis_dir.is_dir()
    assert paths.simulation_dir == paths.root / "simulation" and paths.simulation_dir.is_dir()
    assert not any(paths.simulation_dir.iterdir())  # handed to the simulation empty
    assert paths.manifest.parent == paths.root != paths.simulation_dir
    assert paths.manifest.name == "run_manifest.json" and paths.integrity_manifest.name == "artifacts.sha256"
    with pytest.raises(StorageError, match="already exists"):
        layout.create_run_directory("SCN-001", "run-1")


@pytest.mark.parametrize("scenario_id, run_id", [("..", "r"), ("SCN", "../x"), ("a/b", "r"), ("SCN", "")])
def test_run_directory_rejects_unsafe_identifiers(layout, scenario_id, run_id):
    with pytest.raises(ValueError):
        layout.create_run_directory(scenario_id, run_id)


def test_run_directory_requires_initialized_storage(write_config):
    layout = StorageLayout.from_config(load_app_config([write_config()], environ={}).config.storage)
    with pytest.raises(StorageError, match="storage init"):
        layout.create_run_directory("SCN-001", "run-1")


class TestAtomicWrite:
    def test_overwrite_and_no_overwrite(self, tmp_path):
        target = tmp_path / "f.txt"
        atomic_write_text(target, "one")
        atomic_write_text(target, "two")
        assert target.read_text() == "two"
        with pytest.raises(StorageError, match="refusing to overwrite"):
            atomic_write_text(target, "three", overwrite=False)
        assert target.read_text() == "two"
        assert os.listdir(tmp_path) == ["f.txt"]

    def test_failure_keeps_previous_content_and_cleans_up(self, tmp_path, monkeypatch):
        target = tmp_path / "f.txt"
        atomic_write_text(target, "original")

        def broken_replace(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", broken_replace)
        with pytest.raises(OSError, match="disk full"):
            atomic_write_bytes(target, b"partial")
        assert target.read_text() == "original"
        assert os.listdir(tmp_path) == ["f.txt"]

    def test_json_is_strict(self, tmp_path):
        atomic_write_json(tmp_path / "ok.json", {"a": 1})
        assert json.loads((tmp_path / "ok.json").read_text()) == {"a": 1}
        with pytest.raises(ValueError):
            atomic_write_json(tmp_path / "nan.json", {"a": float("nan")})
        assert not (tmp_path / "nan.json").exists()

    def test_missing_directory(self, tmp_path):
        with pytest.raises(StorageError, match="directory does not exist"):
            atomic_write_text(tmp_path / "absent" / "f", "x")


def test_all_18_storage_categories_resolve_and_initialize(tmp_path, write_config):
    from conftest import base_config

    abs_backups = tmp_path / "external-backups"
    doc = base_config(tmp_path / "custom-root")
    doc["storage"]["backups"] = {"path": str(abs_backups)}
    loaded = load_app_config([write_config(doc)], environ={})
    layout = StorageLayout.from_config(loaded.config.storage)
    layout.initialize()

    assert layout.root == tmp_path / "custom-root"
    assert layout.database_path == tmp_path / "custom-root" / "database" / "experiments.sqlite"
    assert layout.experiments_dir == tmp_path / "custom-root" / "experiments"
    assert layout.logs.manager_dir == tmp_path / "custom-root" / "logs" / "manager"
    assert layout.logs.simulation_dir == tmp_path / "custom-root" / "logs" / "simulation"
    assert layout.logs.sumo_dir == tmp_path / "custom-root" / "logs" / "sumo"
    assert layout.logs.omnetpp_dir == tmp_path / "custom-root" / "logs" / "omnetpp"
    assert layout.logs.veins_dir == tmp_path / "custom-root" / "logs" / "veins"
    assert layout.logs.cacc_dir == tmp_path / "custom-root" / "logs" / "cacc"
    assert layout.logs.communication_dir == tmp_path / "custom-root" / "logs" / "communication"
    assert layout.logs.events_dir == tmp_path / "custom-root" / "logs" / "events"
    assert layout.telemetry_dir == tmp_path / "custom-root" / "telemetry"
    assert layout.analysis_dir == tmp_path / "custom-root" / "analysis"
    assert layout.verification_dir == tmp_path / "custom-root" / "verification"
    assert layout.manifests_dir == tmp_path / "custom-root" / "manifests"
    assert layout.integrity_dir == tmp_path / "custom-root" / "integrity"
    assert layout.archives_dir == tmp_path / "custom-root" / "archives"
    assert layout.backups_dir == abs_backups  # absolute path preserved
    assert layout.temporary_dir == tmp_path / "custom-root" / "temporary"
    for directory in layout.directories:
        assert directory.is_dir()


@pytest.mark.parametrize("missing_key", ["logs", "telemetry", "analysis", "verification", "manifests", "integrity"])
def test_missing_required_storage_category_fails_validation(tmp_path, write_config, missing_key):
    from conftest import base_config
    from errors import ConfigurationError

    doc = base_config(tmp_path / "data")
    del doc["storage"][missing_key]
    with pytest.raises(ConfigurationError, match=f"storage.{missing_key}: Field required"):
        load_app_config([write_config(doc)], environ={})


def test_storage_path_inside_git_repo_rejected_for_new_categories(tmp_path, write_config):
    from conftest import base_config
    from errors import ConfigurationError

    repo = tmp_path / "repo"
    repo.mkdir()
    doc = base_config(tmp_path / "data")
    doc["storage"]["logs"]["sumo"] = {"path": str(repo / "sumo-logs")}
    with pytest.raises(ConfigurationError, match="storage.logs.sumo"):
        load_app_config([write_config(doc)], environ={}, forbidden_storage_parent=repo)


def test_changing_storage_root_and_categories_relocates_all_outputs_without_code_changes(
    tmp_path, write_config, make_script, make_repo
):
    """Regression test: changing storage.root and category names moves every runtime output."""
    import logging
    import sys

    from app_logging import MANAGER_LOG_FILE, configure_logging
    from artifacts.index import verify_run_directory
    from conftest import base_config
    from database import UnitOfWork, create_sqlite_engine, session_factory
    from database.migrations import upgrade
    from orchestration.coordinator import RunCoordinator
    from runner.local import LocalSubprocessRunner
    from scenario.loader import load_scenario

    sim_repo = make_repo("sim-relocate")
    script = make_script("sim", "import pathlib, sys; (pathlib.Path(sys.argv[1]) / 'out.csv').write_text('a,b\\n1,2\\n')\n")
    alt_root = tmp_path / "relocated-root"

    doc = base_config(
        alt_root,
        simulation={"repository_path": str(sim_repo), "allow_dirty": False},
        execution={
            "backend": "local",
            "timeout_s": 30,
            "command": [sys.executable, str(script), "{output_dir}"],
            "quiescence_s": 0.1,
        },
    )
    doc["storage"]["experiments"] = {"path": "custom_runs"}
    doc["storage"]["telemetry"] = {"path": "custom_telemetry"}
    doc["storage"]["analysis"] = {"path": "custom_analysis"}
    doc["storage"]["verification"] = {"path": "custom_verification"}
    doc["storage"]["logs"]["manager"] = {"path": "custom_logs/mgr"}

    loaded = load_app_config([write_config(doc)], environ={})
    layout = StorageLayout.from_config(loaded.config.storage)
    layout.initialize()
    configure_logging(loaded.config.logging, log_dir=layout.logs.manager_dir)
    logging.getLogger("test.relocate").info("relocated manager log line")
    upgrade(layout.database_path)

    scn_file = tmp_path / "SCN-REL.yaml"
    scn_file.write_text("scenario_id: SCN-REL\nname: Relocate\nconfiguration_version: '1'\nenabled: true\nparameters: {}\n")

    engine = create_sqlite_engine(layout.database_path)
    try:
        uow = lambda: UnitOfWork(session_factory(engine))
        coordinator = RunCoordinator(
            loaded_config=loaded,
            layout=layout,
            runner=LocalSubprocessRunner(terminate_grace_s=1.0),
            manager_repository=None,
            unit_of_work=uow,
            environ={},
        )
        r1 = coordinator.execute(load_scenario(scn_file), seed=0)
        r2 = coordinator.execute(load_scenario(scn_file), seed=1)
    finally:
        engine.dispose()

    assert r1.run_id != r2.run_id
    run1_dir = r1.manifest_path.parent
    run2_dir = r2.manifest_path.parent
    assert run1_dir != run2_dir
    assert run1_dir == alt_root / "custom_runs" / "SCN-REL" / r1.run_id
    assert (run1_dir / "custom_telemetry").is_dir()
    assert (run1_dir / "custom_analysis").is_dir()
    assert (run1_dir / "custom_verification").is_dir()
    assert (run1_dir / "simulation" / "out.csv").is_file()
    assert (alt_root / "custom_logs" / "mgr" / MANAGER_LOG_FILE).is_file()
    assert "relocated manager log line" in (alt_root / "custom_logs" / "mgr" / MANAGER_LOG_FILE).read_text()
    assert verify_run_directory(run1_dir).ok is True
    assert verify_run_directory(run2_dir).ok is True
