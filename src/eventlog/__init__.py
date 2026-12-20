"""Structured JSONL event logging (named ``eventlog`` to avoid shadowing the stdlib ``logging``)."""

from eventlog.jsonl import JsonlEventWriter, read_events, serialize_event
from eventlog.models import Severity, SimulationEvent

__all__ = ["JsonlEventWriter", "Severity", "SimulationEvent", "read_events", "serialize_event"]
