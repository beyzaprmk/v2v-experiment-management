"""Markdown report of one stored run.

Consumes only persisted outputs (manifest, integrity manifest); it never
executes a simulation and never computes metrics.
"""

from pathlib import Path

from v2v_experiment_manager.artifacts.index import verify_run_directory
from v2v_experiment_manager.errors import ArtifactIntegrityError
from v2v_experiment_manager.manifest.writer import read_manifest
from v2v_experiment_manager.provenance.git import GitProvenance
from v2v_experiment_manager.storage.layout import MANIFEST_FILE


def _git_line(label: str, git: GitProvenance) -> str:
    commit = git.commit or "unknown"
    dirty = {True: "dirty", False: "clean", None: "unknown"}[git.dirty]
    return f"| {label} | `{git.status}` | `{commit}` | {git.branch or '-'} | {dirty} |"


def render_run_report(run_dir: Path) -> str:
    manifest = read_manifest(run_dir / MANIFEST_FILE)
    result = manifest.result
    lines = [
        f"# Run report: {manifest.run_id}",
        "",
        f"- Scenario: `{manifest.scenario_id}` ({manifest.scenario.name}, configuration version {manifest.scenario.configuration_version})",
        f"- Seed: {manifest.seed}",
        f"- Status: **{manifest.status}**",
        f"- Backend: {manifest.backend.name}",
        f"- Contract version: {manifest.contract_version}",
    ]
    if result is not None:
        lines += [
            f"- Return code: {result.return_code}",
            f"- Wall-clock duration: {result.duration_s:.3f} s ({result.started_at.isoformat()} to {result.ended_at.isoformat()})",
        ]
    if manifest.failure_reason:
        lines.append(f"- Failure reason: {manifest.failure_reason}")
    lines += [
        "",
        "## Source provenance",
        "",
        "| Repository | Status | Commit | Branch | Working tree |",
        "|---|---|---|---|---|",
        _git_line("experiment manager", manifest.provenance.manager),
        _git_line("simulation", manifest.provenance.simulation),
        "",
        "## Tool versions",
        "",
        "| Tool | Status | Reported | Expected | Matches |",
        "|---|---|---|---|---|",
    ]
    for name, tool in sorted(manifest.environment.tool_versions.items()):
        matches = {True: "yes", False: "**no**", None: "-"}[tool.matches_expected]
        lines.append(f"| {name} | {tool.status} | {tool.output or '-'} | {tool.expected or '-'} | {matches} |")

    lines += ["", "## Artifact integrity", ""]
    try:
        report = verify_run_directory(run_dir)
        lines.append(f"{'OK' if report.ok else '**FAILED**'}: {report.summary()}")
        for label, items in (("missing", report.missing), ("mismatched", report.mismatched), ("unexpected", report.unexpected)):
            lines += [f"- {label}: `{item}`" for item in items]
    except ArtifactIntegrityError as exc:
        lines.append(f"**Not verifiable**: {exc}")

    lines += ["", "_No measurements or metrics are reported: the simulation output contract is not yet agreed._", ""]
    return "\n".join(lines)
