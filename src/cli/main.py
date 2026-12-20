"""Command-line interface: argument parsing and delegation only.

Exit codes: 0 success; 1 the operation ran but its outcome is negative (run not completed,
integrity or validation failure); 2 configuration or usage error; 130 interrupted run.
"""

import argparse
import json
import logging
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

import yaml

from version import __version__
from app_logging import configure_logging
from config.loader import LoadedConfig, load_app_config
from errors import ConfigurationError, ExperimentManagerError

log = logging.getLogger("v2v_experiment_manager.cli")

DEFAULT_CONFIG = Path("configs/manager.yaml")
_SOURCE_ROOT = Path(__file__).resolve().parents[2]


def manager_repository() -> Path | None:
    """The experiment manager's own Git work tree, when running from a source checkout."""
    return _SOURCE_ROOT if (_SOURCE_ROOT / ".git").exists() else None


def _config_paths(arguments: list[str] | None) -> list[Path]:
    if arguments:
        return [Path(p) for p in arguments]
    if os.environ.get("V2V_EM_CONFIG"):
        return [Path(p) for p in os.environ["V2V_EM_CONFIG"].split(os.pathsep) if p]
    return [DEFAULT_CONFIG]


@dataclass
class Context:
    args: argparse.Namespace
    # Database engines created for this invocation; ``close`` disposes them.
    _engines: list[Any] = field(default_factory=list)

    @cached_property
    def environment_ref(self) -> str | None:
        return (
            getattr(self.args, "environment", None)
            or getattr(self.args, "global_environment", None)
            or os.environ.get("V2V_EM_ENVIRONMENT")
            or None
        )

    @cached_property
    def environment_profile(self):  # noqa: ANN201 - UserEnvironmentProfile | None
        if not self.environment_ref:
            return None
        from config.resolver import resolve_environment_ref

        base_dir = manager_repository() or Path.cwd()
        return resolve_environment_ref(
            self.environment_ref,
            environments_dir=(base_dir / "configs" / "environments").resolve(),
            schemas_dir=(base_dir / "configs" / "schemas").resolve(),
            environ=os.environ,
        )

    @cached_property
    def loaded(self) -> LoadedConfig:
        loaded = load_app_config(
            _config_paths(self.args.config),
            forbidden_storage_parent=manager_repository(),
            environment_profile=self.environment_profile,
        )
        from storage.layout import StorageLayout

        layout = StorageLayout.from_config(loaded.config.storage)
        configure_logging(loaded.config.logging, log_dir=layout.logs.manager_dir)
        return loaded

    @cached_property
    def layout(self):  # noqa: ANN201 - StorageLayout, imported lazily
        from storage.layout import StorageLayout

        return StorageLayout.from_config(self.loaded.config.storage)

    def unit_of_work_factory(self) -> Callable[[], Any]:
        from database import UnitOfWork, create_sqlite_engine, session_factory
        from database.migrations import require_current

        require_current(self.layout.database_path)
        engine = create_sqlite_engine(self.layout.database_path)
        self._engines.append(engine)
        factory = session_factory(engine)
        return lambda: UnitOfWork(factory)

    def close(self) -> None:
        while self._engines:
            self._engines.pop().dispose()


def _print_json(document: Any) -> None:
    print(json.dumps(document, indent=2, ensure_ascii=False, default=str))


# -- commands -------------------------------------------------------------------------------


def cmd_config_validate(ctx: Context) -> int:
    loaded = ctx.loaded
    print("configuration valid")
    for source in loaded.sources:
        print(f"  source {source.path} sha256={source.sha256}")
    print(f"  effective sha256={loaded.effective_sha256}")
    print(f"  backend={loaded.config.execution.backend} storage.root={loaded.config.storage.root}")
    if loaded.config.execution.command is None:
        print("  note: execution.command is not configured; 'run' is unavailable until it is set")
    return 0


def cmd_storage_init(ctx: Context) -> int:
    ctx.layout.initialize()
    for directory in ctx.layout.directories:
        print(f"ok {directory}")
    return 0


def cmd_db_upgrade(ctx: Context) -> int:
    from database.migrations import current_revision, upgrade

    upgrade(ctx.layout.database_path)
    print(f"database {ctx.layout.database_path} at revision {current_revision(ctx.layout.database_path)}")
    return 0


def cmd_db_status(ctx: Context) -> int:
    from database.migrations import current_revision, head_revision

    current, head = current_revision(ctx.layout.database_path), head_revision()
    print(f"database={ctx.layout.database_path} current={current or '<none>'} head={head}")
    return 0 if current == head else 1


def cmd_db_backup(ctx: Context) -> int:
    from archive.backup import backup_database

    result = backup_database(ctx.layout.database_path, ctx.layout.backups_dir)
    print(f"backup {result.path} sha256={result.sha256}")
    return 0


def cmd_db_restore(ctx: Context) -> int:
    from archive.backup import restore_database

    target = Path(ctx.args.target) if ctx.args.target else ctx.layout.database_path
    restore_database(Path(ctx.args.backup), target, replace=ctx.args.replace)
    print(f"restored {ctx.args.backup} -> {target}")
    return 0


def cmd_contracts_show(ctx: Context) -> int:
    from contracts import registry
    from contracts.version import CONTRACT_VERSION

    _print_json({"contract_version": CONTRACT_VERSION, "schema_sha256": registry.schema_sha256()})
    return 0


def cmd_provenance_show(ctx: Context) -> int:
    from provenance.environment import collect_environment, filter_environment
    from provenance.git import collect_git_provenance

    config = ctx.loaded.config
    repo = manager_repository()
    document: dict[str, Any] = {
        "manager": collect_git_provenance(repo).model_dump(mode="json") if repo else None,
        "simulation": (
            collect_git_provenance(config.simulation.repository_path).model_dump(mode="json")
            if config.simulation.repository_path
            else None
        ),
        "environment": collect_environment(
            config.provenance, filter_environment(os.environ, config.execution.environment_allowlist)
        ).model_dump(mode="json"),
    }
    _print_json(document)
    return 0


def cmd_scenario_validate(ctx: Context) -> int:
    from scenario.loader import load_scenario, load_scenarios

    for raw in ctx.args.paths:
        path = Path(raw)
        for item in load_scenarios(path) if path.is_dir() else [load_scenario(path)]:
            state = "enabled" if item.scenario.enabled else "disabled"
            print(f"ok {item.scenario.scenario_id} ({state}) {item.source_path} sha256={item.source_sha256}")
    return 0


def _parse_overrides(pairs: Sequence[str]) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise ConfigurationError(f"--param expects NAME=VALUE, got {pair!r}")
        overrides[key] = yaml.safe_load(value) if value else ""
    return overrides


def cmd_run(ctx: Context) -> int:
    from domain.enums import RunStatus
    from orchestration.coordinator import RunCoordinator
    from runner.factory import create_runner
    from scenario.loader import load_scenario

    loaded = load_scenario(Path(ctx.args.scenario))
    use_profiles = bool(
        ctx.environment_ref
        or ctx.args.profile
        or ctx.args.dry_run
        or ctx.args.preflight
        or loaded.scenario.execution_profile
    )
    if use_profiles:
        coordinator = RunCoordinator(
            loaded_config=ctx.loaded,
            layout=ctx.layout,
            runner=create_runner(ctx.loaded.config.execution),
            manager_repository=manager_repository(),
            unit_of_work=None if (ctx.args.no_db or ctx.args.dry_run or ctx.args.preflight) else ctx.unit_of_work_factory(),
            environ=os.environ,
        )
        plan = coordinator.plan_run(
            loaded,
            seed=ctx.args.seed,
            environment_ref=ctx.environment_ref,
            execution_profile_ref=ctx.args.profile,
            overrides=_parse_overrides(ctx.args.param),
            run_preflight=bool(ctx.args.preflight),
        )
        if ctx.args.dry_run or ctx.args.preflight:
            _print_json(plan.redacted_dict())
            if ctx.args.preflight and any(not r.passed for r in plan.validation_results):
                return 1
            return 0
        result = coordinator.execute_with_plan(loaded, plan)
    else:
        coordinator = RunCoordinator(
            loaded_config=ctx.loaded,
            layout=ctx.layout,
            runner=create_runner(ctx.loaded.config.execution),
            manager_repository=manager_repository(),
            unit_of_work=None if ctx.args.no_db else ctx.unit_of_work_factory(),
            environ=os.environ,
        )
        result = coordinator.execute(loaded, seed=ctx.args.seed, overrides=_parse_overrides(ctx.args.param))
    _print_json(result.model_dump(mode="json"))
    if result.status is RunStatus.INTERRUPTED:
        return 130
    return 0 if result.status is RunStatus.COMPLETED else 1


def cmd_artifacts_verify(ctx: Context) -> int:
    """Compare files with artifacts.sha256 and report the integrity status recorded at hashing time.

    Matching hashes are not enough: if the hashes were taken while a process of the run might
    still have been running or writing, the recorded status is 'unverified' and so is the run.
    """
    from artifacts.index import verify_run_directory
    from errors import ContractError
    from manifest.writer import read_manifest
    from storage.layout import MANIFEST_FILE

    run_dir = Path(ctx.args.run_dir)
    report = verify_run_directory(run_dir)
    print(report.summary())
    for label in ("missing", "mismatched", "unexpected"):
        for item in getattr(report, label):
            print(f"  {label}: {item}")
    try:
        integrity = read_manifest(run_dir / MANIFEST_FILE).integrity
    except (OSError, ContractError, ValueError) as exc:
        print(f"recorded integrity: unknown (manifest unreadable: {exc})")
        return 1
    if integrity is None:
        print("recorded integrity: none (the run was not finalized)")
        return 1
    print(f"recorded integrity: {integrity.status}")
    for reason in integrity.reasons:
        print(f"  reason: {reason}")
    return 0 if report.ok and integrity.status == "verified" else 1


def cmd_archive_run(ctx: Context) -> int:
    from archive.run_archive import archive_run
    from manifest.writer import read_manifest
    from storage.layout import MANIFEST_FILE

    run_dir = Path(ctx.args.run_dir)
    manifest = read_manifest(run_dir / MANIFEST_FILE)
    result = archive_run(run_dir, ctx.layout.archives_dir, scenario_id=manifest.scenario_id, run_id=manifest.run_id)
    print(f"archive {result.path} sha256={result.sha256}")
    return 0


def cmd_report_run(ctx: Context) -> int:
    from reporting.run_report import render_run_report

    print(render_run_report(Path(ctx.args.run_dir)))
    return 0


def cmd_metrics_list(ctx: Context) -> int:
    from metrics.definitions import load_metric_catalog

    catalog = load_metric_catalog()
    print(f"metric definitions version {catalog.definitions_version}")
    for metric in catalog.metrics:
        print(f"  {metric.metric_id:<18} {metric.status:<9} [{metric.unit}] {metric.name}; open questions: {len(metric.open_questions)}")
    return 0


def cmd_metrics_record(ctx: Context) -> int:
    from domain.enums import MetricValidity
    from metrics.definitions import MetricRecord
    from persistence import metric_result_row
    from utils.time import utc_now

    validity = MetricValidity(ctx.args.validity)
    record = MetricRecord(
        metric_id=ctx.args.metric_id,
        run_id=ctx.args.run_id,
        scenario_id=ctx.args.scenario_id,
        value=ctx.args.value,
        unit=ctx.args.unit,
        valid=(validity is MetricValidity.VALID),
        validity=validity,
        calculation_method=ctx.args.method,
        source_artifact=ctx.args.source_artifact,
        n_samples=ctx.args.n_samples,
        n_missing=ctx.args.n_missing,
        computed_at=utc_now(),
    )
    with ctx.unit_of_work_factory()() as repository:
        repository.add_metric_result(metric_result_row(record))
    _print_json(record.model_dump(mode="json"))
    return 0


def cmd_metrics_show(ctx: Context) -> int:
    from persistence import metric_result_from_row

    with ctx.unit_of_work_factory()() as repository:
        rows = (
            repository.metric_results_for_run(ctx.args.run_id)
            if ctx.args.run_id
            else repository.list_metric_results()
        )
    _print_json([metric_result_from_row(r).model_dump(mode="json") for r in rows])
    return 0


def cmd_verification_record(ctx: Context) -> int:
    from domain.enums import VerificationOutcome
    from persistence import verification_result_row
    from utils.time import utc_now
    from verification.models import EvidenceRef, VerificationResult

    evidence = tuple(
        EvidenceRef(kind="artifact", ref=item) for item in (ctx.args.evidence or [])
    )
    result = VerificationResult(
        test_id=ctx.args.test_id,
        outcome=VerificationOutcome(ctx.args.outcome),
        evaluated_at=utc_now(),
        run_id=ctx.args.run_id,
        requirement_id=ctx.args.requirement_id,
        scenario_id=ctx.args.scenario_id,
        expected_result=ctx.args.expected,
        actual_result=ctx.args.actual,
        acceptance_criterion=ctx.args.criterion,
        evidence=evidence,
        notes=ctx.args.notes,
    )
    with ctx.unit_of_work_factory()() as repository:
        repository.add_verification_result(verification_result_row(result))
    _print_json(result.model_dump(mode="json"))
    return 0


def _verification_store(ctx: Context, catalog_path: Path):  # noqa: ANN202
    from persistence import requirement_row, verification_test_row
    from verification.requirements import load_verification_catalog

    catalog = load_verification_catalog(catalog_path)
    uow = ctx.unit_of_work_factory()
    with uow() as repository:
        for requirement in catalog.requirements:
            repository.upsert_requirement(requirement_row(requirement))
        for test in catalog.tests:
            repository.upsert_verification_test(verification_test_row(test), test.requirement_ids)
    return catalog, uow


def cmd_verification_sync(ctx: Context) -> int:
    catalog, _ = _verification_store(ctx, Path(ctx.args.catalog))
    print(f"synchronized {len(catalog.requirements)} requirements and {len(catalog.tests)} verification tests")
    return 0


def cmd_verification_import_junit(ctx: Context) -> int:
    from persistence import verification_result_row
    from utils.time import utc_now
    from verification.traceability import results_from_junit

    catalog, uow = _verification_store(ctx, Path(ctx.args.catalog))
    results = results_from_junit(Path(ctx.args.report), catalog.tests, evaluated_at=utc_now())
    with uow() as repository:
        for result in results:
            repository.add_verification_result(verification_result_row(result))
    for result in results:
        print(f"  {result.test_id:<28} {result.outcome}")
    return 0


def cmd_verification_matrix(ctx: Context) -> int:
    from persistence import verification_result_from_row
    from verification.requirements import load_verification_catalog
    from verification.traceability import build_matrix

    catalog = load_verification_catalog(Path(ctx.args.catalog))
    with ctx.unit_of_work_factory()() as repository:
        results = [verification_result_from_row(row) for row in repository.verification_results()]
    print("| Requirement | Status | Tests (latest outcome) |")
    print("|---|---|---|")
    for row in build_matrix(catalog.requirements, catalog.tests, results):
        tests = ", ".join(f"{t}: {row.outcomes[t] or 'no result'}" for t in row.test_ids) or "-"
        print(f"| {row.requirement_id} | {row.status} | {tests} |")
    return 0


# -- parser ---------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="v2v-em", description="V2V experiment manager")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "-c", "--config", action="append", metavar="FILE",
        help="application configuration file; repeat to overlay (default: $V2V_EM_CONFIG or configs/manager.yaml)",
    )
    parser.add_argument(
        "-e", "--environment", dest="global_environment", metavar="ENV",
        help="authoritative user environment profile ID or YAML path (e.g. configs/environments/user-a.yaml)",
    )
    groups = parser.add_subparsers(dest="group", required=True)
    commands: dict[str, Any] = {}  # group name -> its sub-command action

    def add(group: str, name: str | None, handler: Callable[[Context], int], help_text: str) -> argparse.ArgumentParser:
        if name is None:
            sub = groups.add_parser(group, help=help_text)
        else:
            if group not in commands:
                commands[group] = groups.add_parser(group, help=f"{group} commands").add_subparsers(
                    dest="command", required=True
                )
            sub = commands[group].add_parser(name, help=help_text)
        sub.set_defaults(handler=handler)
        return sub

    add("config", "validate", cmd_config_validate, "validate the application configuration")
    add("storage", "init", cmd_storage_init, "create the external storage directories")
    add("db", "upgrade", cmd_db_upgrade, "create or migrate the database to the latest revision")
    add("db", "status", cmd_db_status, "show the database revision")
    add("db", "backup", cmd_db_backup, "create a safe SQLite backup in the backups directory")
    restore = add("db", "restore", cmd_db_restore, "restore a backup")
    restore.add_argument("backup")
    restore.add_argument("--target", help="restore target (default: the configured database)")
    restore.add_argument("--replace", action="store_true", help="replace an existing target database")
    add("contracts", "show", cmd_contracts_show, "show contract version and schema hashes")
    add("provenance", "show", cmd_provenance_show, "show Git and environment provenance")
    scenario = add("scenario", "validate", cmd_scenario_validate, "validate scenario files or directories")
    scenario.add_argument("paths", nargs="+")
    run = add("run", None, cmd_run, "execute one run of a scenario")
    run.add_argument("scenario", help="scenario YAML file")
    run.add_argument("--seed", type=int, help="random seed (default: defaults.seed)")
    run.add_argument("--param", action="append", default=[], metavar="NAME=VALUE", help="override a parameter (YAML value)")
    run.add_argument("--environment", help="user environment profile ID or YAML path")
    run.add_argument("--profile", help="execution profile ID or YAML path")
    run.add_argument("--dry-run", action="store_true", help="resolve and print the execution plan without launching")
    run.add_argument("--preflight", action="store_true", help="resolve plan and run preflight validation without launching")
    run.add_argument("--no-db", action="store_true", help="do not register the run in the database")
    verify = add("artifacts", "verify", cmd_artifacts_verify, "verify a run directory against artifacts.sha256")
    verify.add_argument("run_dir")
    archive = add("archive", "run", cmd_archive_run, "archive a verified run directory")
    archive.add_argument("run_dir")
    report = add("report", "run", cmd_report_run, "render a Markdown report of a stored run")
    report.add_argument("run_dir")
    add("metrics", "list", cmd_metrics_list, "list metric definitions and their status")
    mrec = add("metrics", "record", cmd_metrics_record, "persist a run-linked metric result in SQLite")
    mrec.add_argument("--metric-id", required=True)
    mrec.add_argument("--run-id", required=True)
    mrec.add_argument("--scenario-id", required=True)
    mrec.add_argument("--unit", required=True)
    mrec.add_argument("--method", required=True)
    mrec.add_argument("--validity", required=True, choices=["valid", "invalid", "not_applicable", "insufficient_data"])
    mrec.add_argument("--value", type=float, default=None)
    mrec.add_argument("--source-artifact", default=None)
    mrec.add_argument("--n-samples", type=int, default=0)
    mrec.add_argument("--n-missing", type=int, default=0)
    mshow = add("metrics", "show", cmd_metrics_show, "list persisted metric results from SQLite")
    mshow.add_argument("--run-id", default=None)
    for name, handler, help_text in (
        ("sync", cmd_verification_sync, "store requirements and tests from a catalog"),
        ("matrix", cmd_verification_matrix, "print the requirement traceability matrix"),
    ):
        add("verification", name, handler, help_text).add_argument("catalog")
    vrec = add("verification", "record", cmd_verification_record, "persist a run-linked verification result in SQLite")
    vrec.add_argument("--test-id", required=True)
    vrec.add_argument("--outcome", required=True, choices=["pass", "fail", "inconclusive", "not_executed", "not_applicable"])
    vrec.add_argument("--run-id", default=None)
    vrec.add_argument("--requirement-id", default=None)
    vrec.add_argument("--scenario-id", default=None)
    vrec.add_argument("--expected", default=None)
    vrec.add_argument("--actual", default=None)
    vrec.add_argument("--criterion", default=None)
    vrec.add_argument("--evidence", action="append", default=[])
    vrec.add_argument("--notes", default=None)
    junit = add("verification", "import-junit", cmd_verification_import_junit, "record results from a pytest JUnit report")
    junit.add_argument("catalog")
    junit.add_argument("report")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    ctx = Context(args)
    try:
        return args.handler(ctx)
    except ExperimentManagerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        ctx.close()


if __name__ == "__main__":
    raise SystemExit(main())
