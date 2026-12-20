"""Git provenance of a repository at a configurable path (not assumed to be a submodule).

Values are only reported as known when they were actually read from git: anything that could
not be determined is ``None`` together with a non-``verified`` status and a ``detail`` text.
Requires git >= 2.0 (only long-standing plumbing commands are used).
"""

import hashlib
import os
import subprocess
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict

_GIT_TIMEOUT_S = 30.0


class GitStatus(StrEnum):
    VERIFIED = "verified"
    NO_COMMITS = "no_commits"
    NOT_A_REPOSITORY = "not_a_repository"
    GIT_UNAVAILABLE = "git_unavailable"
    ERROR = "error"


class GitProvenance(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: GitStatus
    path: str
    commit: str | None = None
    branch: str | None = None
    dirty: bool | None = None
    changed_paths: int | None = None
    diff_sha256: str | None = None
    remote_url: str | None = None
    detail: str | None = None


def sanitize_remote_url(url: str) -> str:
    """Remove user-info (possible credentials) from URL-style remotes.

    ``https://user:token@host/repo.git`` -> ``https://host/repo.git``. scp-style remotes
    (``git@host:org/repo.git``) carry only a user name and are kept unchanged.
    """
    if "://" not in url:
        return url
    parts = urlsplit(url)
    if "@" not in parts.netloc:
        return url
    host = parts.netloc.rsplit("@", 1)[1]
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


class _Git:
    def __init__(self, path: Path, executable: str) -> None:
        self.path = path
        self.executable = executable
        self.env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "LC_ALL": "C",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
        }
        if "HOME" in os.environ:  # git reads safe.directory and user config from HOME
            self.env["HOME"] = os.environ["HOME"]

    def run(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [self.executable, "-C", str(self.path), *args],
            capture_output=True,
            env=self.env,
            timeout=_GIT_TIMEOUT_S,
            check=False,
        )


def collect_git_provenance(path: Path, *, git_executable: str = "git") -> GitProvenance:
    """Collect commit, branch, dirty state and sanitized remote of the repository at ``path``."""
    path = path.resolve()
    if not path.is_dir():
        return GitProvenance(status=GitStatus.NOT_A_REPOSITORY, path=str(path), detail="directory does not exist")
    git = _Git(path, git_executable)
    try:
        top = git.run("rev-parse", "--show-toplevel")
        if top.returncode != 0:
            message = top.stderr.decode(errors="replace").strip()
            status = GitStatus.NOT_A_REPOSITORY if "not a git repository" in message.lower() else GitStatus.ERROR
            return GitProvenance(status=status, path=str(path), detail=message or None)
        toplevel = Path(top.stdout.decode().strip()).resolve()
        detail = None if toplevel == path else f"requested path {path} is inside work tree {toplevel}"

        head = git.run("rev-parse", "--verify", "-q", "HEAD^{commit}")
        commit = head.stdout.decode().strip() if head.returncode == 0 else None

        symbolic = git.run("symbolic-ref", "--short", "-q", "HEAD")
        branch = symbolic.stdout.decode().strip() if symbolic.returncode == 0 else None

        porcelain = git.run("status", "--porcelain", "--untracked-files=normal")
        if porcelain.returncode != 0:
            raise RuntimeError(porcelain.stderr.decode(errors="replace").strip())
        entries = [line for line in porcelain.stdout.decode(errors="replace").splitlines() if line]
        tracked_changes = any(not line.startswith("??") for line in entries)

        diff_sha256 = None
        if commit is not None and tracked_changes:
            diff = git.run("diff", "HEAD", "--binary")
            if diff.returncode != 0:
                raise RuntimeError(diff.stderr.decode(errors="replace").strip())
            diff_sha256 = hashlib.sha256(diff.stdout).hexdigest()

        remote = git.run("config", "--get", "remote.origin.url")
        remote_url = sanitize_remote_url(remote.stdout.decode().strip()) if remote.returncode == 0 else None
    except FileNotFoundError:
        return GitProvenance(status=GitStatus.GIT_UNAVAILABLE, path=str(path), detail=f"{git_executable!r} not found")
    except (subprocess.TimeoutExpired, RuntimeError, OSError) as exc:
        return GitProvenance(status=GitStatus.ERROR, path=str(path), detail=str(exc))

    return GitProvenance(
        status=GitStatus.VERIFIED if commit else GitStatus.NO_COMMITS,
        path=str(toplevel),
        commit=commit,
        branch=branch,
        dirty=bool(entries),
        changed_paths=len(entries),
        diff_sha256=diff_sha256,
        remote_url=remote_url,
        detail=detail if commit else "repository has no commits" + (f"; {detail}" if detail else ""),
    )
