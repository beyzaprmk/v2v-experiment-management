"""Shared fixtures. Everything runs in temporary directories; no Docker, no real simulation."""

import os
import stat
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from config.loader import LoadedConfig, load_app_config

# Neutral identity for throwaway test repositories.
GIT_IDENTITY = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *GIT_IDENTITY, *args],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": os.environ["PATH"], "HOME": str(repo), "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C"},
    )
    return completed.stdout.strip()


@pytest.fixture
def make_repo(tmp_path: Path) -> Callable[..., Path]:
    """Create a Git repository with the given files committed (``files`` maps path -> content)."""

    def factory(name: str = "repo", files: dict[str, str] | None = None, *, commit: bool = True) -> Path:
        repo = tmp_path / name
        repo.mkdir()
        git(repo, "init", "-q")
        for relative, content in (files or {"README": "test\n"}).items():
            path = repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        if commit:
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", "initial")
        return repo

    return factory


@pytest.fixture
def make_script(tmp_path: Path) -> Callable[[str, str], Path]:
    """Create an executable Python script (a controlled stand-in for an external process)."""

    def factory(name: str, body: str) -> Path:
        path = tmp_path / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body))
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    return factory


def base_config(data_root: Path, **sections: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "config_version": 1,
        "storage": {
            "root": str(data_root),
            "database": {"path": "database/experiments.sqlite"},
            "experiments": {"path": "experiments"},
            "logs": {
                "manager": {"path": "logs/manager"},
                "simulation": {"path": "logs/simulation"},
                "sumo": {"path": "logs/sumo"},
                "omnetpp": {"path": "logs/omnetpp"},
                "veins": {"path": "logs/veins"},
                "cacc": {"path": "logs/cacc"},
                "communication": {"path": "logs/communication"},
                "events": {"path": "logs/events"},
            },
            "telemetry": {"path": "telemetry"},
            "analysis": {"path": "analysis"},
            "verification": {"path": "verification"},
            "manifests": {"path": "manifests"},
            "integrity": {"path": "integrity"},
            "archives": {"path": "archives"},
            "backups": {"path": "backups"},
            "temporary": {"path": "temporary"},
        },
        "execution": {"backend": "local", "timeout_s": 30, "terminate_grace_s": 2},
    }
    for key, value in sections.items():
        config[key] = {**config.get(key, {}), **value} if isinstance(value, dict) else value
    return config


@pytest.fixture
def write_config(tmp_path: Path) -> Callable[..., Path]:
    def factory(document: dict[str, Any] | None = None, name: str = "manager.yaml") -> Path:
        path = tmp_path / "configs" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump(document if document is not None else base_config(tmp_path / "data")))
        return path

    return factory


@pytest.fixture
def loaded_config(write_config: Callable[..., Path], tmp_path: Path) -> Callable[..., LoadedConfig]:
    def factory(**sections: Any) -> LoadedConfig:
        return load_app_config([write_config(base_config(tmp_path / "data", **sections))], environ={})

    return factory
