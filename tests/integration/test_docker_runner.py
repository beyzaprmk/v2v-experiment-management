"""DockerExecRunner against a fake ``docker`` executable. Docker itself is never invoked."""

import json
from pathlib import Path, PurePosixPath

import pytest

from v2v_experiment_manager.config.models import DockerConfig, ExecutionConfig
from v2v_experiment_manager.domain.enums import BackendName, RunStatus
from v2v_experiment_manager.domain.models import RunResult, RunSpec
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.runner import DockerExecRunner, LocalSubprocessRunner, SimulationRunner, create_runner

FAKE_DOCKER = """
import json, os, sys, time
state = os.environ["HOME"]
with open(os.path.join(state, "calls.jsonl"), "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1] == "inspect":
    path = os.path.join(state, "inspect.json")
    if not os.path.exists(path):
        print("Error: No such container", file=sys.stderr); sys.exit(1)
    print(open(path).read()); sys.exit(0)
if sys.argv[1] == "exec" and "cleanup" in sys.argv:
    # run-scoped container cleanup (CONTAINER_CLEANUP_SCRIPT): report what the state file says
    leftover = open(os.path.join(state, "leftover")).read().split() if os.path.exists(os.path.join(state, "leftover")) else []
    survivors = open(os.path.join(state, "survivors")).read().split() if os.path.exists(os.path.join(state, "survivors")) else []
    print("found " + " ".join(leftover)); print("survivors " + " ".join(survivors)); sys.exit(1 if survivors else 0)
if sys.argv[1] == "exec":
    behaviour = open(os.path.join(state, "behaviour")).read().strip() if os.path.exists(os.path.join(state, "behaviour")) else "ok"
    if behaviour == "sleep":
        time.sleep(60)
    print("container says hi")
    sys.exit(0 if behaviour == "ok" else 4)
"""


@pytest.fixture
def docker_env(tmp_path, make_script):
    state = tmp_path / "docker-state"
    state.mkdir()
    data = tmp_path / "data"
    sim = tmp_path / "sim"
    (data / "experiments" / "SCN-001" / "run-1").mkdir(parents=True)
    sim.mkdir()
    config = DockerConfig(
        executable=str(make_script("docker", FAKE_DOCKER)),
        container="sim-container",
        path_mappings=[{"host": data, "container": "/workspace/data"}, {"host": sim, "container": "/workspace/sim"}],
    )
    runner = DockerExecRunner(config, terminate_grace_s=1, host_environ={"HOME": str(state), "SECRET_TOKEN": "x"})
    return runner, state, data, sim


def write_inspect(state: Path, *, running=True, mounts=()):
    (state / "inspect.json").write_text(json.dumps([{"State": {"Running": running}, "Mounts": list(mounts)}]))


def calls(state: Path):
    return [json.loads(line) for line in (state / "calls.jsonl").read_text().splitlines()]


def spec_for(data: Path, sim: Path, **overrides):
    values = dict(run_id="run-1", scenario_id="SCN-001", seed=1, simulation_repository=sim, working_directory=sim,
                  output_directory=data / "experiments" / "SCN-001" / "run-1", argv=["./run.sh", "--seed", "1"],
                  environment={"OMNETPP_OPTS": "-u Cmdenv"}, timeout_s=10)
    values.update(overrides)
    return RunSpec(**values)


class TestPreflight:
    def test_running_container_with_matching_mounts(self, docker_env):
        runner, state, data, sim = docker_env
        write_inspect(state, mounts=[
            {"Source": str(data), "Destination": "/workspace/data"},
            {"Source": str(sim.parent), "Destination": "/workspace"},  # a parent mount also covers a mapping
        ])
        runner.check()
        assert calls(state)[0] == ["inspect", "--type", "container", "sim-container"]

    def test_stopped_container_is_not_started(self, docker_env):
        runner, state, data, sim = docker_env
        write_inspect(state, running=False)
        with pytest.raises(RunnerError, match="not running .*not started by this tool"):
            runner.check()
        assert all(call[0] == "inspect" for call in calls(state))

    def test_missing_mount_is_reported(self, docker_env):
        runner, state, data, sim = docker_env
        write_inspect(state, mounts=[{"Source": str(data), "Destination": "/workspace/data"}])
        with pytest.raises(RunnerError, match="mounts cannot be added with docker exec"):
            runner.check()

    def test_mount_to_a_different_host_path_is_rejected(self, docker_env, tmp_path):
        runner, state, data, sim = docker_env
        write_inspect(state, mounts=[{"Source": str(tmp_path / "other"), "Destination": "/workspace/data"},
                                     {"Source": str(sim), "Destination": "/workspace/sim"}])
        with pytest.raises(RunnerError, match=str(data)):
            runner.check()

    def test_unknown_container_and_missing_executable(self, docker_env):
        runner, state, *_ = docker_env
        with pytest.raises(RunnerError, match="No such container"):
            runner.check()
        broken = DockerExecRunner(runner.config.model_copy(update={"executable": "/nonexistent/docker"}))
        with pytest.raises(RunnerError, match="not found"):
            broken.check()


class TestExecution:
    def test_argv_paths_and_environment(self, docker_env):
        runner, state, data, sim = docker_env
        spec = spec_for(data, sim)
        assert runner.process_path(spec.output_directory) == PurePosixPath("/workspace/data/experiments/SCN-001/run-1")
        result = runner.execute(spec)
        assert result.status is RunStatus.COMPLETED and result.backend is BackendName.DOCKER
        assert result.stdout_path.read_text() == "container says hi\n"
        assert calls(state)[-2] == [
            "exec", "--workdir", "/workspace/sim", "--env", "OMNETPP_OPTS=-u Cmdenv", "--env", "V2V_EM_RUN_ID=run-1",
            "sim-container", "./run.sh", "--seed", "1",
        ]
        cleanup_call = calls(state)[-1]
        assert cleanup_call[:4] == ["exec", "sim-container", "sh", "-c"] and cleanup_call[-2:] == ["V2V_EM_RUN_ID=run-1", "1"]
        assert result.process_cleanup.status == "verified"

    def test_host_environment_is_not_forwarded(self, docker_env):
        runner, *_ = docker_env
        assert runner.process_environment({"PATH": "/usr/bin", "HOME": "/h"}, ["PATH"], {"A": "1"}) == {"A": "1"}
        assert "SECRET_TOKEN" not in runner._client_env  # noqa: SLF001 - client env is allowlisted too

    def test_failure_and_timeout_are_normalized(self, docker_env):
        runner, state, data, sim = docker_env
        (state / "behaviour").write_text("fail")
        assert runner.execute(spec_for(data, sim)).return_code == 4
        (state / "behaviour").write_text("sleep")
        out = data / "experiments" / "SCN-001" / "run-2"
        out.mkdir()
        (state / "leftover").write_text("101 102")
        result = runner.execute(spec_for(data, sim, run_id="run-2", output_directory=out, timeout_s=0.5))
        assert result.status is RunStatus.TIMED_OUT
        # The container processes of the run are terminated by marker and reported.
        assert result.process_cleanup.status == "verified" and result.process_cleanup.leftover_after_exit >= 2
        assert any("container pids 101 102" in s for s in result.process_cleanup.signals)

    def test_container_survivor_makes_cleanup_failed(self, docker_env):
        runner, state, data, sim = docker_env
        (state / "leftover").write_text("101")
        (state / "survivors").write_text("101")
        result = runner.execute(spec_for(data, sim))
        assert result.status is RunStatus.COMPLETED  # the exit code is preserved ...
        assert result.process_cleanup.status == "failed"  # ... but the run is not shown to be clean
        assert result.process_cleanup.survivors == ("container pid 101",)

    def test_unusable_cleanup_report_is_unverified(self, docker_env, monkeypatch):
        runner, state, data, sim = docker_env
        assert runner.terminate_run_in_container("run-x").status == "verified"
        broken = DockerExecRunner(runner.config.model_copy(update={"executable": "/nonexistent/docker"}))
        assert broken.terminate_run_in_container("run-x").status == "unverified"

    def test_unmapped_output_directory_fails_before_starting(self, docker_env, tmp_path):
        runner, state, data, sim = docker_env
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        with pytest.raises(RunnerError, match="not covered by execution.docker.path_mappings"):
            runner.execute(spec_for(data, sim, output_directory=elsewhere))
        assert not (state / "calls.jsonl").exists()


def test_factory_and_common_interface(tmp_path):
    local = create_runner(ExecutionConfig(backend="local", timeout_s=1))
    docker = create_runner(ExecutionConfig(
        backend="docker", timeout_s=1,
        docker={"container": "c", "path_mappings": [{"host": str(tmp_path), "container": "/w"}]},
    ))
    assert isinstance(local, LocalSubprocessRunner) and isinstance(docker, DockerExecRunner)
    for runner in (local, docker):
        assert isinstance(runner, SimulationRunner)
        assert runner.execute.__annotations__["return"] is RunResult
