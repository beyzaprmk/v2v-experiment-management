"""External experiment storage layout derived strictly from ``StorageConfig``.

All storage categories (database, experiments, component logs, telemetry, analysis,
verification, manifests, integrity, archives, backups, temporary) are resolved from
configuration rather than hardcoded in Python.
"""

from dataclasses import dataclass
from pathlib import Path

from config.models import StorageConfig, StoragePathEntry
from errors import StorageError
from utils.ids import validate_identifier

# Stable per-run contract filenames (defined by contract 1.1.0 / run_manifest schema).
MANIFEST_FILE = "run_manifest.json"
EXECUTION_PLAN_FILE = "execution_plan.json"
EXECUTION_REQUEST_FILE = "execution_request.json"
STDOUT_FILE = "stdout.log"
STDERR_FILE = "stderr.log"
INTEGRITY_FILE = "artifacts.sha256"
ANALYSIS_DIR = "analysis"
SIMULATION_DIR = "simulation"  # the only directory the simulation is given to write into
EVENTS_FILE = "events.jsonl"  # reserved for events emitted by the simulation
MANAGER_EVENTS_FILE = "manager_events.jsonl"  # lifecycle events written by the experiment manager


def _run_subdir_name(entry: StoragePathEntry) -> Path:
    """Derive a run-scoped relative subdirectory path from a configured ``StoragePathEntry``."""
    return Path(entry.path.name) if entry.path.is_absolute() else entry.path


@dataclass(frozen=True)
class StorageLogsLayout:
    """Resolved global log directories for every configured component."""

    manager_dir: Path
    simulation_dir: Path
    sumo_dir: Path
    omnetpp_dir: Path
    veins_dir: Path
    cacc_dir: Path
    communication_dir: Path
    events_dir: Path

    @property
    def directories(self) -> tuple[Path, ...]:
        return (
            self.manager_dir,
            self.simulation_dir,
            self.sumo_dir,
            self.omnetpp_dir,
            self.veins_dir,
            self.cacc_dir,
            self.communication_dir,
            self.events_dir,
        )


@dataclass(frozen=True)
class RunPaths:
    """All resolved filesystem locations for one isolated simulation run."""

    root: Path
    analysis_subdir: Path = Path(ANALYSIS_DIR)
    telemetry_subdir: Path = Path("telemetry")
    verification_subdir: Path = Path("verification")
    logs_subdir: Path = Path("logs")
    integrity_subdir: Path = Path("integrity")

    @property
    def manifest(self) -> Path:
        return self.root / MANIFEST_FILE

    @property
    def execution_plan(self) -> Path:
        return self.root / EXECUTION_PLAN_FILE

    @property
    def execution_request(self) -> Path:
        return self.root / EXECUTION_REQUEST_FILE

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
        return self.root / self.analysis_subdir

    @property
    def telemetry_dir(self) -> Path:
        return self.root / self.telemetry_subdir

    @property
    def verification_dir(self) -> Path:
        return self.root / self.verification_subdir

    @property
    def logs_dir(self) -> Path:
        return self.root / self.logs_subdir

    @property
    def integrity_dir(self) -> Path:
        return self.root / self.integrity_subdir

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
    logs: StorageLogsLayout
    telemetry_dir: Path
    analysis_dir: Path
    verification_dir: Path
    manifests_dir: Path
    integrity_dir: Path
    archives_dir: Path
    backups_dir: Path
    temporary_dir: Path
    # Configured run-scoped category subdirectories (derived from StorageConfig).
    run_analysis_subdir: Path = Path(ANALYSIS_DIR)
    run_telemetry_subdir: Path = Path("telemetry")
    run_verification_subdir: Path = Path("verification")
    run_logs_subdir: Path = Path("logs")
    run_integrity_subdir: Path = Path("integrity")

    @classmethod
    def from_config(cls, config: StorageConfig) -> "StorageLayout":
        logs = StorageLogsLayout(
            manager_dir=config.resolve(config.logs.manager),
            simulation_dir=config.resolve(config.logs.simulation),
            sumo_dir=config.resolve(config.logs.sumo),
            omnetpp_dir=config.resolve(config.logs.omnetpp),
            veins_dir=config.resolve(config.logs.veins),
            cacc_dir=config.resolve(config.logs.cacc),
            communication_dir=config.resolve(config.logs.communication),
            events_dir=config.resolve(config.logs.events),
        )
        # Derive the top-level run logs subdir from the configured logs.simulation path's first part
        # (e.g. "logs/simulation" -> "logs"), falling back to its name if single-segment.
        sim_log_parts = config.logs.simulation.path.parts
        run_logs_subdir = (
            Path(sim_log_parts[0])
            if (not config.logs.simulation.path.is_absolute() and len(sim_log_parts) >= 1)
            else Path(config.logs.simulation.path.name)
        )
        return cls(
            root=config.root,
            database_path=config.resolve(config.database),
            experiments_dir=config.resolve(config.experiments),
            logs=logs,
            telemetry_dir=config.resolve(config.telemetry),
            analysis_dir=config.resolve(config.analysis),
            verification_dir=config.resolve(config.verification),
            manifests_dir=config.resolve(config.manifests),
            integrity_dir=config.resolve(config.integrity),
            archives_dir=config.resolve(config.archives),
            backups_dir=config.resolve(config.backups),
            temporary_dir=config.resolve(config.temporary),
            run_analysis_subdir=_run_subdir_name(config.analysis),
            run_telemetry_subdir=_run_subdir_name(config.telemetry),
            run_verification_subdir=_run_subdir_name(config.verification),
            run_logs_subdir=run_logs_subdir,
            run_integrity_subdir=_run_subdir_name(config.integrity),
        )

    @property
    def directories(self) -> tuple[Path, ...]:
        return (
            self.root,
            self.database_path.parent,
            self.experiments_dir,
            *self.logs.directories,
            self.telemetry_dir,
            self.analysis_dir,
            self.verification_dir,
            self.manifests_dir,
            self.integrity_dir,
            self.archives_dir,
            self.backups_dir,
            self.temporary_dir,
        )

    def initialize(self) -> None:
        """Create all configured storage directories (idempotent); fail if a path is not a directory."""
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

    def run_paths(self, scenario_id: str, run_id: str) -> RunPaths:
        """Return configured ``RunPaths`` for a run without creating directories."""
        return RunPaths(
            root=self.run_directory(scenario_id, run_id),
            analysis_subdir=self.run_analysis_subdir,
            telemetry_subdir=self.run_telemetry_subdir,
            verification_subdir=self.run_verification_subdir,
            logs_subdir=self.run_logs_subdir,
            integrity_subdir=self.run_integrity_subdir,
        )

    def create_run_directory(self, scenario_id: str, run_id: str) -> RunPaths:
        """Create a new, empty run directory with its configured subdirectories (never reused)."""
        if not self.experiments_dir.is_dir():
            raise StorageError(f"experiments directory does not exist (run 'storage init'): {self.experiments_dir}")
        paths = self.run_paths(scenario_id, run_id)
        paths.root.parent.mkdir(parents=True, exist_ok=True)
        try:
            paths.root.mkdir()
        except FileExistsError:
            raise StorageError(f"run directory already exists, refusing to overwrite: {paths.root}") from None
        for subdir in (
            paths.simulation_dir,
            paths.analysis_dir,
            paths.telemetry_dir,
            paths.verification_dir,
            paths.logs_dir,
            paths.integrity_dir,
        ):
            subdir.mkdir(parents=True, exist_ok=True)
        return paths
