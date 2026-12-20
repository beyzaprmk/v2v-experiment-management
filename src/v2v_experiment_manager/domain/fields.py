"""Reusable validated field types for the domain and manifest models.

``FrozenJsonMapping`` deep-copies its input into read-only structures
(``MappingProxyType`` / ``tuple``), so a frozen model cannot be mutated indirectly, neither
through the object it was built from nor through the value it exposes.
"""

import math
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any

from pydantic import AfterValidator, AwareDatetime, PlainSerializer

from v2v_experiment_manager.utils.ids import validate_identifier
from v2v_experiment_manager.utils.time import ensure_utc, format_utc

JsonScalar = str | int | float | bool | None


def deep_freeze(value: Any, _path: str = "$") -> Any:
    """Return an immutable deep copy of a JSON-compatible value.

    Raises ``ValueError`` for non-JSON values (sets, objects, non-string keys, NaN/inf).
    """
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{_path}: mapping keys must be strings, got {type(key).__name__}")
            frozen[key] = deep_freeze(item, f"{_path}.{key}")
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(deep_freeze(item, f"{_path}[{index}]") for index, item in enumerate(value))
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{_path}: non-finite numbers are not valid JSON values")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise ValueError(f"{_path}: unsupported value type {type(value).__name__}")


def thaw(value: Any) -> Any:
    """Inverse of :func:`deep_freeze`: return plain ``dict``/``list`` copies for serialization."""
    if isinstance(value, Mapping):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw(item) for item in value]
    return value


def _freeze_str_mapping(value: Mapping[str, str]) -> Mapping[str, str]:
    return MappingProxyType(dict(value))


def _require_absolute(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError(f"path must be absolute: {path}")
    return path


FrozenJsonMapping = Annotated[
    Mapping[str, Any],
    AfterValidator(deep_freeze),
    PlainSerializer(thaw, return_type=dict),
]
FrozenStrMapping = Annotated[
    Mapping[str, str],
    AfterValidator(_freeze_str_mapping),
    PlainSerializer(dict, return_type=dict),
]
UtcDatetime = Annotated[
    AwareDatetime,
    AfterValidator(ensure_utc),
    PlainSerializer(format_utc, return_type=str, when_used="json"),
]
Identifier = Annotated[str, AfterValidator(validate_identifier)]
AbsolutePath = Annotated[Path, AfterValidator(_require_absolute)]

__all__ = [
    "AbsolutePath",
    "FrozenJsonMapping",
    "FrozenStrMapping",
    "Identifier",
    "JsonScalar",
    "UtcDatetime",
    "deep_freeze",
    "thaw",
]
