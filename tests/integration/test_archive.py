import tarfile

import pytest

from v2v_experiment_manager.archive.run_archive import archive_path, archive_run, verify_archive
from v2v_experiment_manager.artifacts.index import index_run_directory, write_integrity_manifest
from v2v_experiment_manager.errors import ArtifactIntegrityError, StorageError


@pytest.fixture
def run_dir(tmp_path):
    root = tmp_path / "experiments" / "SCN-001" / "run-1"
    (root / "analysis").mkdir(parents=True)
    (root / "stdout.log").write_text("out\n")
    (root / "run_manifest.json").write_text("{}")
    write_integrity_manifest(root, index_run_directory(root, "run-1").records)
    return root


def test_archive_and_verify(run_dir, tmp_path):
    result = archive_run(run_dir, tmp_path / "archives", scenario_id="SCN-001", run_id="run-1")
    assert result.path == tmp_path / "archives" / "SCN-001" / "run-1.tar.gz"
    assert verify_archive(result.path).ok
    with tarfile.open(result.path) as archive:
        assert "run-1/run_manifest.json" in archive.getnames()
    assert (run_dir / "stdout.log").exists()  # original left in place
    with pytest.raises(StorageError, match="already exists"):
        archive_run(run_dir, tmp_path / "archives", scenario_id="SCN-001", run_id="run-1")


def test_tampered_run_is_not_archived(run_dir, tmp_path):
    (run_dir / "stdout.log").write_text("changed\n")
    with pytest.raises(ArtifactIntegrityError, match="mismatched=1"):
        archive_run(run_dir, tmp_path / "archives", scenario_id="SCN-001", run_id="run-1")
    assert not archive_path(tmp_path / "archives", "SCN-001", "run-1").exists()


def test_corrupted_archive_is_detected(run_dir, tmp_path):
    result = archive_run(run_dir, tmp_path / "archives", scenario_id="SCN-001", run_id="run-1")
    with result.path.open("ab") as handle:
        handle.write(b"garbage")
    with pytest.raises(ArtifactIntegrityError, match="does not match its checksum"):
        verify_archive(result.path)
