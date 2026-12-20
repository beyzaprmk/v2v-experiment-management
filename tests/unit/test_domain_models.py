from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from v2v_experiment_manager.domain.models import BackendName, ExperimentScenario, RunResult, RunSpec, RunStatus


def spec_kwargs(tmp_path: Path, **overrides):
    values = dict(
        run_id="run-1",
        scenario_id="SCN-001",
        seed=42,
        parameters={"platoon": {"size": 4, "ids": ["a", "b"]}},
        simulation_repository=tmp_path,
        working_directory=tmp_path,
        output_directory=tmp_path / "out",
        argv=["sim", "--seed", "42"],
        environment={"LANG": "C"},
        timeout_s=10,
    )
    values.update(overrides)
    return values


def result_kwargs(tmp_path: Path, **overrides):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    values = dict(
        run_id="run-1", backend=BackendName.LOCAL, status=RunStatus.COMPLETED, return_code=0, duration_s=1.5,
        timed_out=False, started_at=start, ended_at=start + timedelta(seconds=1.5),
        stdout_path=tmp_path / "stdout.log", stderr_path=tmp_path / "stderr.log",
    )
    values.update(overrides)
    return values


class TestRunSpecImmutability:
    def test_attributes_cannot_be_reassigned(self, tmp_path):
        spec = RunSpec(**spec_kwargs(tmp_path))
        with pytest.raises(ValidationError):
            spec.seed = 1

    def test_nested_parameters_cannot_be_mutated(self, tmp_path):
        spec = RunSpec(**spec_kwargs(tmp_path))
        with pytest.raises(TypeError):
            spec.parameters["platoon"]["size"] = 10
        with pytest.raises(TypeError):
            spec.environment["LANG"] = "x"
        assert isinstance(spec.parameters["platoon"]["ids"], tuple)
        assert isinstance(spec.argv, tuple)

    def test_source_objects_are_copied(self, tmp_path):
        parameters = {"platoon": {"size": 4}}
        argv = ["sim"]
        spec = RunSpec(**spec_kwargs(tmp_path, parameters=parameters, argv=argv))
        parameters["platoon"]["size"] = 99
        argv.append("--evil")
        assert spec.parameters["platoon"]["size"] == 4
        assert spec.argv == ("sim",)

    def test_serializes_back_to_plain_json(self, tmp_path):
        document = RunSpec(**spec_kwargs(tmp_path)).model_dump(mode="json")
        assert document["parameters"] == {"platoon": {"size": 4, "ids": ["a", "b"]}}
        assert document["argv"] == ["sim", "--seed", "42"]
        assert document["contract_version"] == "1.1.0"
        assert RunSpec.model_validate(document) == RunSpec(**spec_kwargs(tmp_path))


@pytest.mark.parametrize(
    "override",
    [
        {"run_id": "../escape"},
        {"run_id": "a/b"},
        {"scenario_id": ""},
        {"seed": -1},
        {"timeout_s": 0},
        {"argv": []},
        {"output_directory": Path("relative")},
        {"parameters": {"x": float("nan")}},
        {"parameters": {"x": {1, 2}}},
        {"unexpected": 1},
    ],
)
def test_run_spec_rejects_invalid_values(tmp_path, override):
    with pytest.raises(ValidationError):
        RunSpec(**spec_kwargs(tmp_path, **override))


class TestRunResult:
    def test_valid_completed(self, tmp_path):
        assert RunResult(**result_kwargs(tmp_path)).status is RunStatus.COMPLETED

    @pytest.mark.parametrize(
        "override, message",
        [
            ({"status": RunStatus.RUNNING}, "terminal status"),
            ({"status": RunStatus.TIMED_OUT}, "timed_out must be true"),
            ({"timed_out": True}, "timed_out must be true"),
            ({"return_code": 1}, "requires return_code 0"),
            ({"ended_at": datetime(2025, 1, 1, tzinfo=UTC)}, "precedes"),
            ({"started_at": datetime(2026, 1, 1)}, "timezone"),
        ],
    )
    def test_inconsistent_results_rejected(self, tmp_path, override, message):
        with pytest.raises(ValidationError, match=message):
            RunResult(**result_kwargs(tmp_path, **override))

    def test_timestamps_normalized_to_utc(self, tmp_path):
        plus2 = timezone(timedelta(hours=2))
        result = RunResult(**result_kwargs(
            tmp_path, started_at=datetime(2026, 1, 1, 2, tzinfo=plus2), ended_at=datetime(2026, 1, 1, 3, tzinfo=plus2)
        ))
        assert result.started_at.utcoffset() == timedelta(0)
        assert result.model_dump(mode="json")["started_at"] == "2026-01-01T00:00:00Z"


def test_scenario_defaults_and_validation():
    scenario = ExperimentScenario(scenario_id="SCN-001", name="Baseline", configuration_version="1")
    assert scenario.enabled is True and dict(scenario.parameters) == {}
    with pytest.raises(ValidationError):
        ExperimentScenario(scenario_id="SCN 001", name="x", configuration_version="1")
