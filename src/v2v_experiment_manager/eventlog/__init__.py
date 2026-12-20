"""Structured JSONL event logging (named ``eventlog`` to avoid shadowing the stdlib ``logging``)."""

from v2v_experiment_manager.eventlog.jsonl import JsonlEventWriter, read_events, serialize_event
from v2v_experiment_manager.eventlog.models import Severity, SimulationEvent

__all__ = ["JsonlEventWriter", "Severity", "SimulationEvent", "read_events", "serialize_event"]
