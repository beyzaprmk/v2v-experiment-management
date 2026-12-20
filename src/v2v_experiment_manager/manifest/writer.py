"""Contract-validated, atomic manifest persistence."""

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from v2v_experiment_manager.contracts import registry
from v2v_experiment_manager.errors import ContractError
from v2v_experiment_manager.manifest.models import RunManifest
from v2v_experiment_manager.storage.atomic import atomic_write_json


def manifest_document(manifest: RunManifest) -> dict[str, Any]:
    """Serialize and validate against the ``run_manifest`` contract."""
    document = manifest.model_dump(mode="json")
    registry.validate("run_manifest", document)
    return document


def write_initial_manifest(path: Path, manifest: RunManifest) -> None:
    """Write the pre-execution manifest; fails if a manifest already exists."""
    atomic_write_json(path, manifest_document(manifest), overwrite=False)


def replace_manifest(path: Path, manifest: RunManifest) -> None:
    """Atomically replace an existing manifest (post-execution update)."""
    if not path.is_file():
        raise ContractError(f"cannot update manifest that does not exist: {path}")
    atomic_write_json(path, manifest_document(manifest), overwrite=True)


def read_manifest(path: Path) -> RunManifest:
    """Load a manifest, validating it against both the contract and the model."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ContractError(f"manifest not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise ContractError(f"manifest is not valid JSON: {path}: {exc}") from exc
    registry.validate("run_manifest", document)
    try:
        return RunManifest.model_validate(document)
    except ValidationError as exc:
        raise ContractError(f"manifest {path} is inconsistent: {exc}") from exc
