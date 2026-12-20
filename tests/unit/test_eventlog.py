import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from v2v_experiment_manager.errors import EventLogError
from v2v_experiment_manager.eventlog.jsonl import JsonlEventWriter, read_events, serialize_event
from v2v_experiment_manager.eventlog.models import Severity, SimulationEvent


def event(**overrides):
    values = dict(run_id="run-1", scenario_id="SCN-001", simulation_time=12.5, component="manager",
                  event_type="run.started", payload={"note": "line1\nline2"})
    values.update(overrides)
    return SimulationEvent(**values)


def test_roundtrip_one_line_per_event(tmp_path):
    path = tmp_path / "events.jsonl"
    events = [event(), event(event_type="run.finished", wall_time=datetime(2026, 1, 1, tzinfo=UTC), simulation_time=None,
                             message_id=17, vehicle_id="v.0", severity=Severity.ERROR)]
    with JsonlEventWriter(path) as writer:
        for e in events:
            writer.write(e)
    lines = path.read_text().splitlines()
    assert len(lines) == 2  # the embedded newline in the payload is escaped
    assert json.loads(lines[1])["wall_time"] == "2026-01-01T00:00:00Z"
    assert list(read_events(path)) == events


def test_simulation_and_wall_time_are_independent(tmp_path):
    e = event(simulation_time=3.0, wall_time=datetime(2026, 1, 1, tzinfo=UTC))
    document = json.loads(serialize_event(e))
    assert document["simulation_time"] == 3.0 and document["wall_time"] == "2026-01-01T00:00:00Z"
    with pytest.raises(ValidationError, match="needs simulation_time, wall_time or both"):
        event(simulation_time=None)


def test_writer_appends_and_never_truncates(tmp_path):
    path = tmp_path / "events.jsonl"
    for _ in range(2):
        with JsonlEventWriter(path) as writer:
            writer.write(event())
    assert len(path.read_text().splitlines()) == 2


@pytest.mark.parametrize(
    "bad",
    [
        {"run_id": "run-1", "component": "c", "event_type": "x"},  # no timestamp
        {"run_id": "../x", "component": "c", "event_type": "x", "simulation_time": 1},
        {"run_id": "run-1", "component": "c", "event_type": "Bad Type", "simulation_time": 1},
        {"run_id": "run-1", "component": "c", "event_type": "x", "simulation_time": -1},
        {"run_id": "run-1", "component": "c", "event_type": "x", "simulation_time": 1, "payload": {"v": float("nan")}},
        {"run_id": "run-1", "component": "c", "event_type": "x", "simulation_time": 1, "surprise": True},
    ],
)
def test_malformed_events_raise_and_write_nothing(tmp_path, bad):
    path = tmp_path / "events.jsonl"
    with JsonlEventWriter(path) as writer, pytest.raises(EventLogError):
        writer.write(bad)
    assert path.read_text() == ""


def test_write_requires_open_writer(tmp_path):
    with pytest.raises(EventLogError, match="not open"):
        JsonlEventWriter(tmp_path / "e.jsonl").write(event())


@pytest.mark.parametrize(
    "content, message",
    [
        ("{not json}\n", "line 1|:1: not valid JSON"),
        ('{"event_id": "e"}\n', ":1:"),
        ("\n", ":1: empty line"),
    ],
)
def test_reader_reports_bad_lines(tmp_path, content, message):
    path = tmp_path / "events.jsonl"
    path.write_text(serialize_event(event()) + "\n" + content)
    with pytest.raises(EventLogError, match=message.replace(":1", ":2")):
        list(read_events(path))


def test_reader_detects_truncated_last_line(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text(serialize_event(event()))  # no trailing newline
    with pytest.raises(EventLogError, match="incomplete last line"):
        list(read_events(path))
