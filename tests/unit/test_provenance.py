import hashlib
import subprocess
import re

import pytest

from conftest import git
from v2v_experiment_manager.config.models import ProvenanceConfig
from v2v_experiment_manager.provenance.environment import (
    ToolVersionStatus,
    collect_environment,
    collect_tool_versions,
    filter_environment,
    query_tool_version,
)
from v2v_experiment_manager.provenance.git import GitStatus, collect_git_provenance, sanitize_remote_url


class TestGitProvenance:
    def test_clean_repository(self, make_repo):
        repo = make_repo(files={"a.txt": "1\n"})
        git(repo, "remote", "add", "origin", "https://example.invalid/org/sim.git")
        p = collect_git_provenance(repo)
        assert p.status is GitStatus.VERIFIED
        assert p.commit == git(repo, "rev-parse", "HEAD") and re.fullmatch(r"[0-9a-f]{40}", p.commit)
        assert p.branch == git(repo, "symbolic-ref", "--short", "HEAD")
        assert p.dirty is False and p.changed_paths == 0 and p.diff_sha256 is None
        assert p.remote_url == "https://example.invalid/org/sim.git"

    def test_modified_tracked_file_is_dirty_with_diff_hash(self, make_repo):
        repo = make_repo(files={"a.txt": "1\n"})
        (repo / "a.txt").write_text("2\n")
        p = collect_git_provenance(repo)
        expected = hashlib.sha256(
            subprocess.run(["git", "-C", str(repo), "diff", "HEAD", "--binary"], capture_output=True).stdout
        ).hexdigest()
        assert p.dirty is True and p.changed_paths == 1 and p.diff_sha256 == expected

    def test_untracked_file_is_dirty_without_diff(self, make_repo):
        repo = make_repo()
        (repo / "new.txt").write_text("x")
        p = collect_git_provenance(repo)
        assert p.dirty is True and p.diff_sha256 is None

    def test_detached_head_has_no_branch(self, make_repo):
        repo = make_repo()
        git(repo, "checkout", "-q", "--detach")
        p = collect_git_provenance(repo)
        assert p.status is GitStatus.VERIFIED and p.branch is None

    def test_repository_without_commits(self, make_repo):
        repo = make_repo(commit=False)
        p = collect_git_provenance(repo)
        assert p.status is GitStatus.NO_COMMITS and p.commit is None and p.dirty is True

    def test_not_a_repository(self, tmp_path):
        (tmp_path / "plain").mkdir()
        assert collect_git_provenance(tmp_path / "plain").status is GitStatus.NOT_A_REPOSITORY
        assert collect_git_provenance(tmp_path / "missing").status is GitStatus.NOT_A_REPOSITORY

    def test_git_unavailable(self, make_repo):
        p = collect_git_provenance(make_repo(), git_executable="/nonexistent/git")
        assert p.status is GitStatus.GIT_UNAVAILABLE and p.commit is None and p.dirty is None

    def test_subdirectory_reports_work_tree(self, make_repo):
        repo = make_repo(files={"sub/x": "1"})
        p = collect_git_provenance(repo / "sub")
        assert p.path == str(repo.resolve()) and "inside work tree" in p.detail

    def test_credentials_removed_from_remote(self, make_repo):
        repo = make_repo()
        git(repo, "remote", "add", "origin", "https://user:s3cr3t@example.invalid/org/sim.git")
        p = collect_git_provenance(repo)
        assert p.remote_url == "https://example.invalid/org/sim.git"
        assert "s3cr3t" not in p.model_dump_json()


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://token@example.invalid/r.git", "https://example.invalid/r.git"),
        ("ssh://git@example.invalid:22/r.git", "ssh://example.invalid:22/r.git"),
        ("git@example.invalid:org/r.git", "git@example.invalid:org/r.git"),
        ("https://example.invalid/r.git", "https://example.invalid/r.git"),
    ],
)
def test_sanitize_remote_url(url, expected):
    assert sanitize_remote_url(url) == expected


def test_filter_environment_uses_allowlist_only():
    environ = {"PATH": "/bin", "LANG": "C", "AWS_SECRET_ACCESS_KEY": "x", "HOME": "/home/u"}
    assert filter_environment(environ, ["PATH", "LANG", "SUMO_HOME"], {"FIXED": "1"}) == {"PATH": "/bin", "LANG": "C", "FIXED": "1"}
    with pytest.raises(ValueError, match="secret-looking"):
        filter_environment(environ, ["AWS_SECRET_ACCESS_KEY"])


class TestToolVersions:
    def test_verified_and_expected_match(self, make_script):
        tool = make_script("fake-sumo", 'print("Eclipse SUMO sumo Version 1.22.0")\n')
        v = query_tool_version([str(tool), "--version"], expected="1.22.0", env={}, timeout_s=10)
        assert v.status is ToolVersionStatus.VERIFIED and v.output == "Eclipse SUMO sumo Version 1.22.0"
        assert v.matches_expected is True

    def test_mismatch_is_explicit(self, make_script):
        tool = make_script("fake-sumo", 'print("Eclipse SUMO sumo Version 1.19.0")\n')
        v = query_tool_version([str(tool)], expected="1.22.0", env={}, timeout_s=10)
        assert v.status is ToolVersionStatus.VERIFIED and v.matches_expected is False

    def test_unavailable_and_error(self, make_script):
        assert query_tool_version(["/nonexistent/tool"], expected=None, env={}, timeout_s=5).status is ToolVersionStatus.UNAVAILABLE
        failing = make_script("failing", "import sys; print('boom', file=sys.stderr); sys.exit(3)\n")
        v = query_tool_version([str(failing)], expected="1", env={}, timeout_s=5)
        assert v.status is ToolVersionStatus.ERROR and "exit code 3" in v.detail and v.matches_expected is None

    def test_timeout(self, make_script):
        slow = make_script("slow", "import time; time.sleep(5)\n")
        v = query_tool_version([str(slow)], expected=None, env={}, timeout_s=0.5)
        assert v.status is ToolVersionStatus.ERROR and "timed out" in v.detail

    def test_collection_marks_unqueryable_tools(self, make_script):
        tool = make_script("fake-sumo", 'print("SUMO 1.22.0")\n')
        config = ProvenanceConfig(
            expected_versions={"sumo": "1.22.0", "veins": "5.3.1", "python": "3.12"},
            tool_version_commands={"sumo": (str(tool),)},
        )
        versions = collect_tool_versions(config, env={})
        assert versions["sumo"].status is ToolVersionStatus.VERIFIED
        assert versions["veins"].status is ToolVersionStatus.NOT_CONFIGURED and versions["veins"].output is None
        assert versions["python"].status is ToolVersionStatus.VERIFIED

    def test_skip_reason_queries_nothing(self, make_script, tmp_path):
        marker = tmp_path / "called"
        tool = make_script("tool", f"open({str(marker)!r}, 'w').write('x')\n")
        config = ProvenanceConfig(tool_version_commands={"sumo": (str(tool),)})
        snapshot = collect_environment(config, env={}, skip_tools_reason="runs in a container")
        assert snapshot.tool_versions["sumo"].status is ToolVersionStatus.NOT_CONFIGURED
        assert snapshot.tool_versions["sumo"].detail == "runs in a container"
        assert not marker.exists()
