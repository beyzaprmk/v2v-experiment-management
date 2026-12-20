import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, StatementError

from v2v_experiment_manager.database import UnitOfWork, create_sqlite_engine, session_factory
from v2v_experiment_manager.database import models as m
from v2v_experiment_manager.database.migrations import alembic_config, current_revision, head_revision, require_current, upgrade
from v2v_experiment_manager.domain.enums import RunStatus
from v2v_experiment_manager.errors import DatabaseError

T0 = datetime(2026, 12, 20, 10, tzinfo=UTC)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "database" / "experiments.sqlite"
    path.parent.mkdir()
    upgrade(path)
    return path


@pytest.fixture
def uow(db_path):
    engine = create_sqlite_engine(db_path)
    factory = session_factory(engine)
    yield lambda: UnitOfWork(factory)
    engine.dispose()


def scenario(sid="SCN-001"):
    return m.Scenario(scenario_id=sid, name="n", description="", configuration_version="1", enabled=True,
                      parameters={"a": 1}, source_sha256=None, registered_at=T0, updated_at=T0)


def run(run_id="run-1", **kw):
    values = dict(run_id=run_id, scenario_id="SCN-001", seed=1, status="running", backend="local",
                  run_directory="/x", created_at=T0)
    values.update(kw)
    return m.Run(**values)


def config_row(run_id="run-1"):
    return m.RunConfiguration(run_id=run_id, scenario_definition={}, parameters={}, argv=["sim"], working_directory="/",
                              environment={}, timeout_s=1, config_effective_sha256="0" * 64)


def env_row(run_id="run-1"):
    return m.EnvironmentSnapshot(run_id=run_id, platform={}, tool_versions={}, manager_git={}, simulation_git={}, captured_at=T0)


class TestMigrations:
    def test_upgrade_creates_schema_at_head(self, db_path):
        assert current_revision(db_path) == head_revision() == "0002"
        require_current(db_path)
        engine = create_sqlite_engine(db_path)
        try:
            tables = set(inspect(engine).get_table_names())
        finally:
            engine.dispose()
        assert tables >= {
            "scenarios", "runs", "run_configurations", "environment_snapshots", "artifacts", "requirements",
            "verification_tests", "requirement_traces", "verification_results", "metric_results",
            "uncertainty_records", "issues", "assessment_records", "alembic_version",
        }

    def test_migration_matches_models(self, db_path):
        engine = create_sqlite_engine(db_path)
        try:
            with engine.connect() as connection:
                diff = compare_metadata(MigrationContext.configure(connection), m.Base.metadata)
        finally:
            engine.dispose()
        assert diff == []

    def test_upgrade_is_idempotent_and_preserves_data(self, db_path, uow):
        with uow() as repo:
            repo.upsert_scenario(scenario())
        upgrade(db_path)
        with uow() as repo:
            assert repo.session.get(m.Scenario, "SCN-001") is not None

    def test_downgrade_is_refused(self, db_path):
        # Neither revision can be downgraded: both would delete experiment records.
        from alembic import command

        with pytest.raises(RuntimeError, match="refusing to downgrade"):
            command.downgrade(alembic_config(db_path), "base")
        assert current_revision(db_path) == "0002"
        with pytest.raises(RuntimeError, match="refusing to downgrade"):
            command.downgrade(alembic_config(db_path), "0001")
        assert current_revision(db_path) == "0002"

    def test_require_current_on_missing_database(self, tmp_path):
        with pytest.raises(DatabaseError, match="run 'db upgrade'"):
            require_current(tmp_path / "absent.sqlite")

    def test_wal_and_foreign_keys_enabled(self, db_path):
        engine = create_sqlite_engine(db_path)
        try:
            with engine.connect() as connection:
                assert connection.execute(text("PRAGMA journal_mode")).scalar() == "wal"
                assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1
        finally:
            engine.dispose()


class TestConstraints:
    def test_foreign_key_enforced(self, uow):
        with pytest.raises(IntegrityError), uow() as repo:
            repo.add_run(run(scenario_id="UNKNOWN"), config_row(), env_row())

    @pytest.mark.parametrize(
        "override",
        [{"status": "exploded"}, {"backend": "cloud"}, {"seed": -5}, {"run_id": "../x"}, {"run_id": "a b"}, {"duration_s": -1}],
    )
    def test_check_constraints(self, uow, override):
        with uow() as repo:
            repo.upsert_scenario(scenario())
        with pytest.raises(IntegrityError), uow() as repo:
            repo.add_run(run(**override), config_row(override.get("run_id", "run-1")), env_row(override.get("run_id", "run-1")))

    def test_artifact_hash_and_uniqueness(self, uow):
        with uow() as repo:
            repo.upsert_scenario(scenario())
            repo.add_run(run(), config_row(), env_row())
        artifact = dict(run_id="run-1", relative_path="stdout.log", artifact_type="stdout", role="raw", size_bytes=1,
                        sha256="a" * 64, modified_at=T0, indexed_at=T0)
        with pytest.raises(IntegrityError), uow() as repo:
            repo.session.add(m.Artifact(**{**artifact, "sha256": "XYZ"}))
        with pytest.raises(IntegrityError), uow() as repo:
            repo.session.add_all([m.Artifact(**artifact), m.Artifact(**artifact)])

    def test_metric_value_required_when_valid(self, uow):
        with uow() as repo:
            repo.upsert_scenario(scenario())
            repo.add_run(run(), config_row(), env_row())
        row = dict(run_id="run-1", metric_id="pdr", definition_version="0.1.0", unit="1", n_samples=0, n_missing=3,
                   computed_at=T0, details={})
        with uow() as repo:
            repo.session.add(m.MetricResult(**row, value=None, valid=False))  # missing data stays NULL
        with pytest.raises(IntegrityError), uow() as repo:
            repo.session.add(m.MetricResult(**row, value=None, valid=True))


class TestTimestampsAndTransactions:
    def test_utc_roundtrip_and_text_format(self, uow, db_path):
        local = datetime(2026, 12, 20, 12, 30, tzinfo=timezone(timedelta(hours=2)))
        with uow() as repo:
            repo.upsert_scenario(scenario())
            repo.add_run(run(created_at=local), config_row(), env_row())
        with uow() as repo:
            stored = repo.get_run("run-1").created_at
        assert stored == local and stored.utcoffset() == timedelta(0)
        with closing(sqlite3.connect(db_path)) as connection:
            raw = connection.execute("SELECT created_at FROM runs").fetchone()[0]
        assert raw == "2026-12-20T10:30:00.000000Z"

    def test_naive_datetime_rejected(self, uow):
        with pytest.raises(StatementError, match="naive datetime"), uow() as repo:
            repo.upsert_scenario(scenario())
            repo.add_run(run(created_at=datetime(2026, 1, 1)), config_row(), env_row())

    def test_unit_of_work_rolls_back_everything(self, uow):
        with pytest.raises(RuntimeError), uow() as repo:
            repo.upsert_scenario(scenario())
            repo.add_run(run(), config_row(), env_row())
            raise RuntimeError("abort")
        with uow() as repo:
            assert repo.get_run("run-1") is None and repo.session.get(m.Scenario, "SCN-001") is None

    def test_finish_run_once_only(self, uow):
        with uow() as repo:
            repo.upsert_scenario(scenario())
            repo.add_run(run(), config_row(), env_row())
        kwargs = dict(status=RunStatus.COMPLETED, started_at=T0, ended_at=T0, duration_s=0.0, return_code=0,
                      timed_out=False, failure_reason=None, manifest_sha256="b" * 64, artifacts=[])
        with uow() as repo:
            repo.finish_run("run-1", **kwargs)
        with pytest.raises(DatabaseError, match="already has terminal status"), uow() as repo:
            repo.finish_run("run-1", **kwargs)
        with pytest.raises(DatabaseError, match="not a terminal status"), uow() as repo:
            repo.add_run(run("run-2"), config_row("run-2"), env_row("run-2"))
            repo.finish_run("run-2", **{**kwargs, "status": RunStatus.RUNNING})
