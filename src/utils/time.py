"""Wall-clock time helpers.

Convention: every *wall-clock* timestamp handled by this package is a timezone-aware
``datetime`` normalized to UTC. Simulation time is never represented by ``datetime``; it is a
float number of simulated seconds and lives in separately named fields.
"""

from datetime import UTC, datetime


def utc_now() -> datetime:
    """Return the current wall-clock time as an aware UTC datetime."""
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    """Return ``value`` converted to UTC; reject naive datetimes."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime is not allowed; wall-clock timestamps must be timezone-aware")
    return value.astimezone(UTC)


def format_utc(value: datetime) -> str:
    """Format an aware datetime as ISO 8601 UTC with a trailing ``Z``."""
    return ensure_utc(value).isoformat().replace("+00:00", "Z")


def compact_utc(value: datetime) -> str:
    """Format as ``YYYYMMDDTHHMMSSZ`` (filesystem and identifier safe)."""
    return ensure_utc(value).strftime("%Y%m%dT%H%M%SZ")
