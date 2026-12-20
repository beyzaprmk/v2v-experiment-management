"""LocalSubprocessRunner against controlled stand-in processes (no simulation is executed)."""

import json
import os
import time

import pytest

from v2v_experiment_manager.domain.enums import BackendName, RunStatus
from v2v_experiment_manager.domain.models import RunSpec
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.runner.local import LocalSubprocessRunner
from v2v_experiment_manager.runner.process import terminate_process_group


@pytest.fixture
def out(tmp_path):
    directory = tmp_path / "out"
    directory.mkdir()
    return directory


def spec(tmp_path, out, argv, timeout_s=10.0, environment=None):
    return RunSpec(run_id="run-1", scenario_id="SCN-001", seed=1, simulation_repository=tmp_path,
                   working_directory=tmp_path, output_directory=out, argv=argv,
                   environment=environment or {}, timeout_s=timeout_s)


def test_success_captures_output_and_duration(tmp_path, out, make_script):
    script = make_script("ok", "import sys; print('out line'); print('err line', file=sys.stderr)\n")
    result = LocalSubprocessRunner().execute(spec(tmp_path, out, [str(script)]))
    assert result.status is RunStatus.COMPLETED and result.return_code == 0 and not result.timed_out
    assert result.backend is BackendName.LOCAL
    assert result.stdout_path.read_text() == "out line\n" and result.stderr_path.read_text() == "err line\n"
    assert 0 < result.duration_s < 10 and result.ended_at >= result.started_at


def test_non_zero_exit_is_failure(tmp_path, out, make_script):
    script = make_script("fail", "import sys; sys.exit(3)\n")
    result = LocalSubprocessRunner().execute(spec(tmp_path, out, [str(script)]))
    assert result.status is RunStatus.FAILED and result.return_code == 3 and result.failure_reason == "exit code 3"


def test_killed_by_signal(tmp_path, out, make_script):
    script = make_script("selfkill", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)\n")
    result = LocalSubprocessRunner().execute(spec(tmp_path, out, [str(script)]))
    assert result.status is RunStatus.FAILED and result.return_code == -9 and "signal 9" in result.failure_reason


def test_launch_failure_is_reported_not_raised(tmp_path, out):
    result = LocalSubprocessRunner().execute(spec(tmp_path, out, [str(tmp_path / "missing-binary")]))
    assert result.status is RunStatus.FAILED and result.return_code is None
    assert "could not start" in result.failure_reason
    assert "could not start" in result.stderr_path.read_text()


def test_timeout_is_reported_as_timed_out(tmp_path, out, make_script):
    # SIGTERM terminates the script whether or not its interpreter has finished starting.
    script = make_script("sleep", "import time; time.sleep(60)\n")
    started = time.monotonic()
    result = LocalSubprocessRunner(terminate_grace_s=2).execute(spec(tmp_path, out, [str(script)], timeout_s=1.0))
    assert time.monotonic() - started < 10
    assert result.status is RunStatus.TIMED_OUT and result.timed_out and result.return_code == -15
    assert "timed out after 1.0 s" in result.failure_reason


# Process-tree termination is tested on ``terminate_process_group`` directly, so that the
# signal is sent only after the stand-in reports it is ready. Driving it through the runner's
# timeout made the outcome depend on interpreter start-up time (it failed under load).

def _wait_for(path, timeout_s=30.0):
    deadline = time.monotonic() + timeout_s
    while not path.exists():
        assert time.monotonic() < deadline, f"stand-in did not become ready: {path} missing"
        time.sleep(0.02)


def _assert_gone(pid, timeout_s=5.0):
    """Wait until ``pid`` no longer exists (a killed orphan is reaped by init asynchronously)."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        assert time.monotonic() < deadline, f"process {pid} is still alive"
        time.sleep(0.02)


def _start_group(script):
    import subprocess

    return subprocess.Popen([str(script)], start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _kill_leftovers(*pids):
    import contextlib
    import signal

    for pid in pids:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def test_termination_reaches_grandchildren(tmp_path, make_script):
    pid_file, ready = tmp_path / "child.pid", tmp_path / "ready"
    script = make_script("tree", f"""
        import pathlib, subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))
        pathlib.Path({str(ready)!r}).write_text("1")
        time.sleep(60)
    """)
    process = _start_group(script)
    try:
        _wait_for(ready)
        grandchild = int(pid_file.read_text())
        assert terminate_process_group(process, grace_s=2) == -15
        _assert_gone(process.pid)
        _assert_gone(grandchild)
    finally:
        _kill_leftovers(process.pid, *([int(pid_file.read_text())] if pid_file.exists() else []))


def test_sigterm_ignoring_leader_is_killed(tmp_path, make_script):
    ready = tmp_path / "ready"
    script = make_script("stubborn", f"""
        import pathlib, signal, time
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        pathlib.Path({str(ready)!r}).write_text("1")
        time.sleep(60)
    """)
    process = _start_group(script)
    try:
        _wait_for(ready)
        assert terminate_process_group(process, grace_s=0.5) == -9
        _assert_gone(process.pid)
    finally:
        _kill_leftovers(process.pid)


def test_sigterm_ignoring_group_member_is_killed_after_leader_exits(tmp_path, make_script):
    """Regression: the group used to be considered terminated as soon as the leader exited."""
    pid_file, ready = tmp_path / "child.pid", tmp_path / "ready"
    script = make_script("orphaning", f"""
        import pathlib, subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c",
            "import pathlib, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "pathlib.Path({str(ready)!r}).write_text('1'); time.sleep(60)"])
        pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))
        time.sleep(60)
    """)
    process = _start_group(script)
    try:
        _wait_for(ready)
        _wait_for(pid_file)
        grandchild = int(pid_file.read_text())
        assert terminate_process_group(process, grace_s=0.5) == -15  # the leader obeys SIGTERM
        _assert_gone(grandchild)
    finally:
        _kill_leftovers(process.pid, *([int(pid_file.read_text())] if pid_file.exists() else []))


def test_only_spec_environment_is_passed(tmp_path, out, make_script, monkeypatch):
    monkeypatch.setenv("SHOULD_NOT_LEAK", "secret")
    script = make_script("env", "import json, os; print(json.dumps(dict(os.environ)))\n")
    result = LocalSubprocessRunner().execute(spec(tmp_path, out, [str(script)], environment={"ONLY": "this"}))
    environment = json.loads(result.stdout_path.read_text())
    environment.pop("__CF_USER_TEXT_ENCODING", None)  # injected by macOS for every process
    environment.pop("LC_CTYPE", None)  # may be injected by the Python runtime on macOS
    assert environment == {"ONLY": "this"}


def test_working_directory_and_argv_without_shell(tmp_path, out, make_script):
    (tmp_path / "work").mkdir()
    script = make_script("cwd", "import json, os, sys; print(json.dumps([os.getcwd(), sys.argv[1:]]))\n")
    s = RunSpec(**{**spec(tmp_path, out, [str(script), "$HOME", "a b; rm -rf /"]).model_dump(),
                   "working_directory": tmp_path / "work"})
    result = LocalSubprocessRunner().execute(s)
    cwd, args = json.loads(result.stdout_path.read_text())
    assert os.path.realpath(cwd) == os.path.realpath(tmp_path / "work")
    assert args == ["$HOME", "a b; rm -rf /"]


def test_existing_output_is_never_overwritten(tmp_path, out, make_script):
    (out / "stdout.log").write_text("previous run")
    script = make_script("ok", "print('x')\n")
    with pytest.raises(RunnerError, match="refusing to overwrite"):
        LocalSubprocessRunner().execute(spec(tmp_path, out, [str(script)]))
    assert (out / "stdout.log").read_text() == "previous run"


def test_missing_directories_raise(tmp_path, out):
    with pytest.raises(RunnerError, match="output directory does not exist"):
        LocalSubprocessRunner().execute(spec(tmp_path, tmp_path / "nope", ["x"]))
    s = RunSpec(**{**spec(tmp_path, out, ["x"]).model_dump(), "working_directory": tmp_path / "nope"})
    with pytest.raises(RunnerError, match="working directory does not exist"):
        LocalSubprocessRunner().execute(s)


def test_interrupt_terminates_child_and_reports_interrupted(tmp_path, out, make_script, monkeypatch):
    import subprocess

    script = make_script("sleep", "import time; time.sleep(60)\n")
    original_wait = subprocess.Popen.wait
    calls = {"n": 0}

    def wait(self, timeout=None):
        # Only the stand-in's own wait is interrupted; the manager also runs short helper
        # processes (the process-table reader of the descendant tracker).
        if list(self.args) == [str(script)]:
            calls["n"] += 1
            if calls["n"] == 1:
                raise KeyboardInterrupt
        return original_wait(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", wait)
    result = LocalSubprocessRunner(terminate_grace_s=2).execute(spec(tmp_path, out, [str(script)]))
    assert result.status is RunStatus.INTERRUPTED and result.return_code == -15
