import hashlib
import os
import shutil
import subprocess

import pytest

from v2v_experiment_manager.artifacts.hashing import sha256_file
from v2v_experiment_manager.artifacts.index import (
    index_run_directory,
    parse_integrity_manifest,
    verify_run_directory,
    write_integrity_manifest,
)
from v2v_experiment_manager.domain.enums import ArtifactRole, ArtifactType
from v2v_experiment_manager.errors import ArtifactIntegrityError, StorageError


@pytest.fixture
def run_dir(tmp_path):
    root = tmp_path / "run-1"
    (root / "analysis").mkdir(parents=True)
    (root / "stdout.log").write_text("hello\n")
    (root / "stderr.log").write_text("")
    (root / "manager_events.jsonl").write_text("{}\n")
    (root / "custom output.dat").write_bytes(os.urandom(2048))
    (root / "analysis" / "summary.json").write_text("{}")
    (root / "run_manifest.json").write_text("{}")  # excluded from the index
    return root


def test_sha256_matches_hashlib_for_large_file(tmp_path):
    path = tmp_path / "big.bin"
    data = os.urandom(3 * 1024 * 1024 + 17)
    path.write_bytes(data)
    assert sha256_file(path) == hashlib.sha256(data).hexdigest()


def test_index_classifies_and_excludes_manager_files(run_dir):
    result = index_run_directory(run_dir, "run-1")
    by_path = {r.relative_path: r for r in result.records}
    assert set(by_path) == {"stdout.log", "stderr.log", "manager_events.jsonl", "custom output.dat", "analysis/summary.json"}
    assert by_path["stdout.log"].artifact_type is ArtifactType.STDOUT and by_path["stdout.log"].role is ArtifactRole.RAW
    assert by_path["manager_events.jsonl"].artifact_type is ArtifactType.MANAGER_EVENT_LOG
    assert by_path["analysis/summary.json"].role is ArtifactRole.DERIVED
    assert by_path["custom output.dat"].artifact_type is ArtifactType.OTHER
    assert by_path["stderr.log"].size_bytes == 0
    assert all(r.run_id == "run-1" and r.sha256 == sha256_file(run_dir / r.relative_path) for r in result.records)


def test_indexing_does_not_modify_files(run_dir):
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in run_dir.rglob("*") if p.is_file()}
    index_run_directory(run_dir, "run-1")
    after = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in run_dir.rglob("*") if p.is_file()}
    assert before == after


def test_symlinks_are_not_followed(run_dir, tmp_path):
    (tmp_path / "outside.txt").write_text("secret")
    (run_dir / "link.txt").symlink_to(tmp_path / "outside.txt")
    result = index_run_directory(run_dir, "run-1")
    assert "link.txt" not in {r.relative_path for r in result.records}
    assert result.skipped == (("link.txt", "symbolic link (not followed)"),)


class TestVerification:
    def test_clean_run_verifies(self, run_dir):
        write_integrity_manifest(run_dir, index_run_directory(run_dir, "run-1").records)
        report = verify_run_directory(run_dir)
        assert report.ok and len(report.verified) == 5

    def test_detects_mismatch_missing_and_unexpected(self, run_dir):
        write_integrity_manifest(run_dir, index_run_directory(run_dir, "run-1").records)
        (run_dir / "stdout.log").write_text("tampered\n")
        (run_dir / "analysis" / "summary.json").unlink()
        (run_dir / "late.txt").write_text("added later")
        report = verify_run_directory(run_dir)
        assert not report.ok
        assert report.mismatched == ["stdout.log"]
        assert report.missing == ["analysis/summary.json"]
        assert report.unexpected == ["late.txt"]

    def test_integrity_manifest_is_never_overwritten(self, run_dir):
        records = index_run_directory(run_dir, "run-1").records
        write_integrity_manifest(run_dir, records)
        with pytest.raises(StorageError):
            write_integrity_manifest(run_dir, records)

    @pytest.mark.parametrize("content", ["nothex  a\n", f"{'0' * 64} a\n", f"{'0' * 64}  a\n{'1' * 64}  a\n"])
    def test_malformed_integrity_manifest(self, tmp_path, content):
        path = tmp_path / "artifacts.sha256"
        path.write_text(content)
        with pytest.raises(ArtifactIntegrityError):
            parse_integrity_manifest(path)

    def test_missing_integrity_manifest(self, tmp_path):
        with pytest.raises(ArtifactIntegrityError, match="not found"):
            verify_run_directory(tmp_path)

    @pytest.mark.skipif(shutil.which("shasum") is None and shutil.which("sha256sum") is None, reason="no sha256 tool")
    def test_compatible_with_standard_checksum_tool(self, run_dir):
        write_integrity_manifest(run_dir, index_run_directory(run_dir, "run-1").records)
        tool = ["sha256sum"] if shutil.which("sha256sum") else ["shasum", "-a", "256"]
        completed = subprocess.run([*tool, "-c", "artifacts.sha256"], cwd=run_dir, capture_output=True, text=True)
        assert completed.returncode == 0, completed.stdout + completed.stderr
