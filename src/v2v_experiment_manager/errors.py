"""Exception hierarchy.

Every error raised deliberately by this package derives from ``ExperimentManagerError`` so
callers (the CLI in particular) can distinguish expected failures from programming errors.
"""


class ExperimentManagerError(Exception):
    """Base class for all expected failures of the experiment manager."""


class ConfigurationError(ExperimentManagerError):
    """Application or experiment configuration is missing, malformed or invalid."""


class ContractError(ExperimentManagerError):
    """A document does not satisfy its versioned JSON Schema contract."""


class StorageError(ExperimentManagerError):
    """A storage path is invalid or an operation would overwrite existing data."""


class RunnerError(ExperimentManagerError):
    """An execution backend is misconfigured or unusable."""


class ProvenanceError(ExperimentManagerError):
    """Provenance requirements are not met (for example a dirty simulation tree)."""


class ArtifactIntegrityError(ExperimentManagerError):
    """Artifacts are missing, unreadable or do not match their recorded hashes."""


class EventLogError(ExperimentManagerError):
    """A structured event could not be validated, serialized or parsed."""


class DatabaseError(ExperimentManagerError):
    """Database initialization, migration, backup or restore failed."""
