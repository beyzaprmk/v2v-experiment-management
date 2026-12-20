"""External experiment storage layout.

::

    <root>/
      database/            SQLite database (location configurable)
      experiments/<scenario_id>/<run_id>/
                           run_manifest.json, manager_events.jsonl, stdout.log, stderr.log,
                           artifacts.sha256     (written by the manager only)
                           simulation/          ({output_dir}: created empty; everything in it is
                                                written by the simulation and kept as raw output,
                                                including any manifest of its own)
                           analysis/            (derived outputs, kept apart from raw outputs)
      archives/<scenario_id>/<run_id>.tar.gz (+ .sha256)
      backups/             SQLite backups (never deleted automatically)
      temporary/
"""

from dataclasses import dataclass
from pathlib import Path

from v2v_experiment_manager.config.models import StorageConfig
from v2v_experiment_manager.errors import StorageError
from v2v_experiment_manager.utils.ids import validate_identifier

MANIFEST_FILE = "run_manifest.json"
EXECUTION_PLAN_FILE = "execution_plan.json"
STDOUT_FILE = "stdout.log"
STDERR_FILE = "stderr.log"
INTEGRITY_FILE = "artifacts.sha256"
ANALYSIS_DIR = "analysis"
SIMULATION_DIR = "simulation"  # the only directory the simulation is given to write into
EVENTS_FILE = "events.jsonl"  # reserved for events emitted by the simulation
MANAGER_EVENTS_FILE = "manager_events.jsonl"  # lifecycle events written by the experiment manager


@dataclass(frozen=True)
class RunPaths:
    root: Path

    @property
    def manifest(self) -> Path:
        return self.root / MANIFEST_FILE

    @property
    def execution_plan(self) -> Path:
        return self.root / EXECUTION_PLAN_FILE

    @property
    def stdout(self) -> Path:
        return self.root / STDOUT_FILE

    @property
    def stderr(self) -> Path:
        return self.root / STDERR_FILE

    @property
    def integrity_manifest(self) -> Path:
        return self.root / INTEGRITY_FILE

    @property
    def analysis_dir(self) -> Path:
        return self.root / ANALYSIS_DIR

    @property
    def simulation_dir(self) -> Path:
        return self.root / SIMULATION_DIR

    @property
    def manager_events(self) -> Path:
        return self.root / MANAGER_EVENTS_FILE


@dataclass(frozen=True)
class StorageLayout:
    root: Path
    database_path: Path
    experiments_dir: Path
    archives_dir: Path
    backups_dir: Path
    temporary_dir: Path

    @classmethod
    def from_config(cls, config: StorageConfig) -> "StorageLayout":
        return cls(
            root=config.root,
            database_path=config.resolve(config.database),
            experiments_dir=config.resolve(config.experiments),
            archives_dir=config.resolve(config.archives),
            backups_dir=config.resolve(config.backups),
            temporary_dir=config.resolve(config.temporary),
        )

    @property
    def directories(self) -> tuple[Path, ...]:
        return (
            self.root,
            self.database_path.parent,
            self.experiments_dir,
            self.archives_dir,
            self.backups_dir,
            self.temporary_dir,
        )

    def initialize(self) -> None:
        """Create the storage directories (idempotent); fail if a path is not a directory."""
        if self.database_path.exists() and not self.database_path.is_file():
            raise StorageError(f"database path exists and is not a file: {self.database_path}")
        for directory in self.directories:
            if directory.exists() and not directory.is_dir():
                raise StorageError(f"storage path exists and is not a directory: {directory}")
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StorageError(f"cannot create storage directory {directory}: {exc}") from exc

    def run_directory(self, scenario_id: str, run_id: str) -> Path:
        validate_identifier(scenario_id, kind="scenario_id")
        validate_identifier(run_id, kind="run_id")
        return self.experiments_dir / scenario_id / run_id

    def create_run_directory(self, scenario_id: str, run_id: str) -> RunPaths:
        """Create a new, empty run directory. An existing run directory is never reused."""
        if not self.experiments_dir.is_dir():
            raise StorageError(f"experiments directory does not exist (run 'storage init'): {self.experiments_dir}")
        run_dir = self.run_directory(scenario_id, run_id)
        run_dir.parent.mkdir(exist_ok=True)
        try:
            run_dir.mkdir()
        except FileExistsError:
            raise StorageError(f"run directory already exists, refusing to overwrite: {run_dir}") from None
        paths = RunPaths(run_dir)
        paths.analysis_dir.mkdir()
        paths.simulation_dir.mkdir()
        return paths
