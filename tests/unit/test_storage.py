import json
import os

import pytest

from v2v_experiment_manager.config.loader import load_app_config
from v2v_experiment_manager.errors import StorageError
from v2v_experiment_manager.storage.atomic import atomic_write_bytes, atomic_write_json, atomic_write_text
from v2v_experiment_manager.storage.layout import StorageLayout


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
