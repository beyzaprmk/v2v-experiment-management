"""Execution environment inspection through explicit allowlists.

Nothing here reads or records the complete process environment: only variables named in the
configured allowlist are copied, and secret-looking names are rejected at configuration time.
Tool versions are recorded only when they can actually be queried; otherwise their status says
why they are unknown.
"""

import platform
import subprocess
from collections.abc import Mapping, Sequence
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from v2v_experiment_manager.config.models import SECRET_NAME_RE, ProvenanceConfig


class PlatformInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    system: str
    release: str
    machine: str
    python_version: str
    python_implementation: str


class ToolVersionStatus(StrEnum):
    VERIFIED = "verified"          # command ran successfully and produced output
    UNAVAILABLE = "unavailable"    # executable not found
    ERROR = "error"                # command failed, timed out or produced no output
    NOT_CONFIGURED = "not_configured"  # no command configured for this tool


class ToolVersion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: ToolVersionStatus
    command: tuple[str, ...] | None = None
    output: str | None = None
    expected: str | None = None
    matches_expected: bool | None = None
    detail: str | None = None


class EnvironmentSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: PlatformInfo
    tool_versions: dict[str, ToolVersion]


def collect_platform() -> PlatformInfo:
    return PlatformInfo(
        system=platform.system(),
        release=platform.release(),
        machine=platform.machine(),
        python_version=platform.python_version(),
        python_implementation=platform.python_implementation(),
    )


def filter_environment(
    environ: Mapping[str, str], allowlist: Sequence[str], fixed: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Return only allowlisted variables that are set, plus configured fixed values."""
    selected = {name: environ[name] for name in allowlist if name in environ}
    selected.update(fixed or {})
    leaked = [name for name in selected if SECRET_NAME_RE.search(name)]
    if leaked:  # defence in depth; configuration validation already rejects these
        raise ValueError(f"refusing to forward secret-looking variables: {', '.join(sorted(leaked))}")
    return selected


def _first_line(data: bytes) -> str | None:
    for line in data.decode(errors="replace").splitlines():
        if line.strip():
            return line.strip()[:500]
    return None


def query_tool_version(
    command: Sequence[str], *, expected: str | None, env: Mapping[str, str], timeout_s: float
) -> ToolVersion:
    argv = tuple(command)
    try:
        completed = subprocess.run(argv, capture_output=True, env=dict(env), timeout=timeout_s, check=False)
    except FileNotFoundError:
        return ToolVersion(status=ToolVersionStatus.UNAVAILABLE, command=argv, expected=expected,
                           detail=f"executable {argv[0]!r} not found")
    except subprocess.TimeoutExpired:
        return ToolVersion(status=ToolVersionStatus.ERROR, command=argv, expected=expected,
                           detail=f"timed out after {timeout_s} s")
    except OSError as exc:
        return ToolVersion(status=ToolVersionStatus.ERROR, command=argv, expected=expected, detail=str(exc))
    output = _first_line(completed.stdout) or _first_line(completed.stderr)
    if completed.returncode != 0 or output is None:
        return ToolVersion(status=ToolVersionStatus.ERROR, command=argv, output=output, expected=expected,
                           detail=f"exit code {completed.returncode}" + ("" if output else ", no output"))
    return ToolVersion(
        status=ToolVersionStatus.VERIFIED,
        command=argv,
        output=output,
        expected=expected,
        matches_expected=None if expected is None else expected in output,
    )


def collect_tool_versions(config: ProvenanceConfig, env: Mapping[str, str]) -> dict[str, ToolVersion]:
    """Query every configured tool; list expected-but-unqueryable tools as ``not_configured``.

    The Python version is that of the running interpreter (always queryable).
    """
    versions: dict[str, ToolVersion] = {}
    for name in sorted(set(config.expected_versions) | set(config.tool_version_commands)):
        expected = config.expected_versions.get(name)
        if name in config.tool_version_commands:
            versions[name] = query_tool_version(
                config.tool_version_commands[name], expected=expected, env=env, timeout_s=config.tool_timeout_s
            )
        elif name == "python":
            actual = platform.python_version()
            versions[name] = ToolVersion(
                status=ToolVersionStatus.VERIFIED,
                output=f"Python {actual}",
                expected=expected,
                matches_expected=None if expected is None else actual.startswith(expected),
                detail="version of the interpreter running the experiment manager",
            )
        else:
            versions[name] = ToolVersion(status=ToolVersionStatus.NOT_CONFIGURED, expected=expected,
                                         detail="no version command configured")
    return versions


def collect_environment(
    config: ProvenanceConfig, env: Mapping[str, str], *, skip_tools_reason: str | None = None
) -> EnvironmentSnapshot:
    """Snapshot of the manager host. With ``skip_tools_reason`` (e.g. the simulation runs in a
    container, so host tools say nothing about it) no tool is queried and the reason is recorded."""
    if skip_tools_reason is None:
        tools = collect_tool_versions(config, env)
    else:
        tools = {
            name: ToolVersion(status=ToolVersionStatus.NOT_CONFIGURED, expected=config.expected_versions.get(name),
                              detail=skip_tools_reason)
            for name in sorted(set(config.expected_versions) | set(config.tool_version_commands))
        }
    return EnvironmentSnapshot(platform=collect_platform(), tool_versions=tools)
