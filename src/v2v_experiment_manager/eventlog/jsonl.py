"""Append-only JSONL event files: exactly one validated JSON object per line.

Malformed events are never silently dropped: writing raises ``EventLogError`` before anything
is written, and reading reports the offending line number.
"""

import json
import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import TracebackType
from typing import Any

from pydantic import ValidationError

from v2v_experiment_manager.contracts import registry
from v2v_experiment_manager.errors import EventLogError
from v2v_experiment_manager.eventlog.models import SimulationEvent


def serialize_event(event: SimulationEvent) -> str:
    """One line of JSON (no trailing newline). JSON escaping guarantees no embedded newlines."""
    document = event.model_dump(mode="json", exclude_none=False)
    try:
        line = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise EventLogError(f"event {event.event_id} cannot be serialized: {exc}") from exc
    registry.validate("simulation_event", document)
    return line


class JsonlEventWriter:
    """Appends events to a file; each ``write`` is one complete line, flushed immediately."""

    def __init__(self, path: Path, *, fsync: bool = False) -> None:
        self.path = path
        self._fsync = fsync
        self._handle = None

    def __enter__(self) -> "JsonlEventWriter":
        self._handle = self.path.open("a", encoding="utf-8")
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self.close()

    def write(self, event: SimulationEvent | Mapping[str, Any]) -> SimulationEvent:
        if self._handle is None:
            raise EventLogError("writer is not open (use it as a context manager)")
        if not isinstance(event, SimulationEvent):
            try:
                event = SimulationEvent.model_validate(event)
            except ValidationError as exc:
                raise EventLogError(f"invalid event: {exc}") from exc
        line = serialize_event(event)
        self._handle.write(line + "\n")
        self._handle.flush()
        if self._fsync:
            os.fsync(self._handle.fileno())
        return event

    def close(self) -> None:
        if self._handle is not None:
            self._handle.flush()
            os.fsync(self._handle.fileno())
            self._handle.close()
            self._handle = None


def read_events(path: Path) -> Iterator[SimulationEvent]:
    """Yield validated events; raise ``EventLogError`` naming the first malformed line."""
    with path.open("r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.endswith("\n"):
                raise EventLogError(f"{path}:{number}: incomplete last line (truncated write?)")
            if not line.strip():
                raise EventLogError(f"{path}:{number}: empty line")
            try:
                document = json.loads(line)
            except json.JSONDecodeError as exc:
                raise EventLogError(f"{path}:{number}: not valid JSON: {exc.msg}") from exc
            errors = registry.iter_errors("simulation_event", document)
            if errors:
                raise EventLogError(f"{path}:{number}: {'; '.join(errors)}")
            try:
                yield SimulationEvent.model_validate(document)
            except ValidationError as exc:
                raise EventLogError(f"{path}:{number}: {exc}") from exc
