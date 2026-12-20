"""Loading, hashing and validating the versioned JSON Schema contracts.

Schemas live in ``schemas/v<MAJOR>/<name>.schema.json`` inside this package, so they are
available both from a source checkout and from an installed distribution.
"""

import hashlib
import json
from collections.abc import Mapping
from functools import cache
from importlib import resources
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from v2v_experiment_manager.contracts.version import CONTRACT_MAJOR, CONTRACT_VERSION
from v2v_experiment_manager.errors import ContractError

CONTRACT_NAMES: tuple[str, ...] = (
    "run_request",
    "run_result",
    "run_manifest",
    "simulation_event",
)

_SCHEMA_PACKAGE = "v2v_experiment_manager.contracts"


def _schema_bytes(name: str) -> bytes:
    if name not in CONTRACT_NAMES:
        raise ContractError(f"unknown contract {name!r}; known: {', '.join(CONTRACT_NAMES)}")
    path = resources.files(_SCHEMA_PACKAGE) / "schemas" / f"v{CONTRACT_MAJOR}" / f"{name}.schema.json"
    return path.read_bytes()


@cache
def load_schema(name: str) -> Mapping[str, Any]:
    """Return the parsed schema for contract ``name``."""
    schema = json.loads(_schema_bytes(name))
    declared = schema.get("x-contract-version")
    if declared != CONTRACT_VERSION:
        raise ContractError(
            f"schema {name} declares contract version {declared!r}, expected {CONTRACT_VERSION!r}"
        )
    return schema


def schema_sha256() -> dict[str, str]:
    """SHA-256 of the raw bytes of every schema file, keyed by contract name."""
    return {name: hashlib.sha256(_schema_bytes(name)).hexdigest() for name in CONTRACT_NAMES}


@cache
def _registry() -> Registry:
    resources_ = [
        (load_schema(name)["$id"], Resource.from_contents(dict(load_schema(name)), DRAFT202012))
        for name in CONTRACT_NAMES
    ]
    return Registry().with_resources(resources_)


@cache
def _validator(name: str) -> Draft202012Validator:
    schema = dict(load_schema(name))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=_registry())


def iter_errors(name: str, document: Any) -> list[str]:
    """Return human-readable validation errors (empty list when valid)."""
    errors = sorted(_validator(name).iter_errors(document), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}" for e in errors]


def validate(name: str, document: Any) -> None:
    """Raise ``ContractError`` if ``document`` does not satisfy contract ``name``."""
    errors = iter_errors(name, document)
    if errors:
        shown = "; ".join(errors[:10])
        more = f" (+{len(errors) - 10} more)" if len(errors) > 10 else ""
        raise ContractError(f"document violates contract {name} {CONTRACT_VERSION}: {shown}{more}")
