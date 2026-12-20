"""Identifier generation and validation.

Identifiers that become path components (scenario and run IDs) are restricted to a safe
character set so they can never escape the storage root (no ``/``, no ``..``).
"""

import re
import secrets
from datetime import datetime

from v2v_experiment_manager.utils.time import compact_utc, utc_now

IDENTIFIER_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"
_IDENTIFIER_RE = re.compile(IDENTIFIER_PATTERN)


def validate_identifier(value: str, *, kind: str = "identifier") -> str:
    """Return ``value`` unchanged if it is a safe identifier, otherwise raise ``ValueError``."""
    if not _IDENTIFIER_RE.fullmatch(value) or value in {".", ".."} or ".." in value:
        raise ValueError(
            f"invalid {kind} {value!r}: use 1-128 characters from [A-Za-z0-9._-], "
            "starting with a letter or digit, without '..'"
        )
    return value


def new_run_id(now: datetime | None = None) -> str:
    """Create a unique, time-sortable run ID such as ``run-20261220T101500Z-3f9a1c2b``."""
    return f"run-{compact_utc(now or utc_now())}-{secrets.token_hex(4)}"
