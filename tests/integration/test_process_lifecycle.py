"""EM-FOUNDATION-003: every process of a run is terminated and the termination is verified.

Stand-in processes only (no simulation). Each stand-in writes the pids it started into a file,
so the test can check afterwards that they are gone.
"""

import os
import signal
import time
from pathlib import Path

import pytest

from v2v_experiment_manager.artifacts.quiescence import assess_integrity, wait_for_quiescence
from v2v_experiment_manager.domain.enums import CleanupStatus, IntegrityStatus, RunStatus
from v2v_experiment_manager.domain.models import ProcessCleanup, RunSpec
from v2v_experiment_manager.runner import process as proc
from v2v_experiment_manager.runner.local import LocalSubprocessRunner


@pytest.fixture
def out(tmp_path):
    directory = tmp_path / "out"
    directory.mkdir()
    return directory


def spec(tmp_path, out, argv, timeout_s=20.0):
    return RunSpec(run_id="run-1", scenario_id="SCN-001", seed=1, simulation_repository=tmp_path,
                   working_directory=tmp_path, output_directory=out, argv=argv, environment={}, timeout_s=timeout_s)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def assert_gone(pid: int, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while alive(pid):
        assert time.monotonic() < deadline, f"process {pid} is still alive"
        time.sleep(0.02)


def read_pids(path: Path, n: int, timeout_s: float = 20.0) -> list[int]:
    deadline = time.monotonic() + timeout_s
    while True:
        if path.exists():
            pids = [int(p) for p in path.read_text().split()]
            if len(pids) >= n:
                return pids
        assert time.monotonic() < deadline, f"stand-in did not report {n} pid(s)"
        time.sleep(0.02)


# A leader that starts a background child and exits immediately with code 0 (like a launcher
# that leaves a SUMO instance behind). ``mode`` selects how the child behaves.
LEADER = """
import os, signal, sys, time
pidfile, mode = sys.argv[1], sys.argv[2]
child = os.fork()
if child == 0:
    if mode == "setsid":
        os.setsid()                     # leaves the run's process group
    if mode == "ignore_term":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    with open(pidfile, "a") as f:
        f.write(f"{os.getpid()}\\n")
    time.sleep(120)
    os._exit(0)
# wait until the child has registered, so the tracker can see it before the leader exits
while not os.path.exists(pidfile) or not open(pidfile).read().strip():
    time.sleep(0.01)
time.sleep(0.5)
sys.exit(int(sys.argv[3]) if len(sys.argv) > 3 else 0)
"""


@pytest.mark.parametrize("mode", ["plain", "ignore_term", "setsid"])
def test_processes_left_after_normal_exit_are_terminated(tmp_path, out, make_script, mode):
    pidfile = tmp_path / "pids"
    script = make_script("leader", LEADER)
    result = LocalSubprocessRunner(terminate_grace_s=1).execute(spec(tmp_path, out, [str(script), str(pidfile), mode]))
    (child,) = read_pids(pidfile, 1)
    assert_gone(child)
    assert result.status is RunStatus.COMPLETED and result.return_code == 0  # leader's exit code preserved
    cleanup = result.process_cleanup
    assert cleanup.status is CleanupStatus.VERIFIED, cleanup
    assert cleanup.leftover_after_exit >= 1 and cleanup.signals and not cleanup.survivors
    if mode == "setsid":
        assert any("left process group" in s for s in cleanup.signals)
    if mode == "ignore_term":
        assert any(s.startswith("SIGKILL") for s in cleanup.signals)


def test_failed_leader_keeps_exit_code_and_children_are_terminated(tmp_path, out, make_script):
    pidfile = tmp_path / "pids"
    script = make_script("leader", LEADER)
    result = LocalSubprocessRunner(terminate_grace_s=1).execute(spec(tmp_path, out, [str(script), str(pidfile), "plain", "3"]))
    (child,) = read_pids(pidfile, 1)
    assert_gone(child)
    assert result.status is RunStatus.FAILED and result.return_code == 3
    assert result.process_cleanup.status is CleanupStatus.VERIFIED


def test_timeout_terminates_escaped_descendant(tmp_path, out, make_script):
    pidfile = tmp_path / "pids"
    script = make_script("hang", """
import os, sys, time
child = os.fork()
if child == 0:
    os.setsid()
    open(sys.argv[1], "a").write(f"{os.getpid()}\\n")
    time.sleep(120); os._exit(0)
time.sleep(120)
""")
    result = LocalSubprocessRunner(terminate_grace_s=1).execute(spec(tmp_path, out, [str(script), str(pidfile)], timeout_s=2.0))
    (child,) = read_pids(pidfile, 1)
    assert_gone(child)
    assert result.status is RunStatus.TIMED_OUT
    assert result.process_cleanup.status is CleanupStatus.VERIFIED


def test_clean_exit_reports_nothing_left(tmp_path, out, make_script):
    script = make_script("ok", "print('done')\n")
    result = LocalSubprocessRunner().execute(spec(tmp_path, out, [str(script)]))
    assert result.process_cleanup.status is CleanupStatus.VERIFIED
    assert result.process_cleanup.leftover_after_exit == 0 and not result.process_cleanup.signals


def test_cleanup_failure_is_reported_not_hidden(tmp_path, monkeypatch, make_script):
    """If a process cannot be terminated, cleanup is 'failed' and the survivor is named."""
    pidfile = tmp_path / "pids"
    script = make_script("leader", LEADER)
    import subprocess

    leader = subprocess.Popen([str(script), str(pidfile), "setsid"], start_new_session=True)
    tracker = proc.DescendantTracker(leader.pid).start()
    (child,) = read_pids(pidfile, 1)
    leader.wait()
    try:
        cleanup = proc.cleanup_after_exit(leader.pid, tracker, 0.2, signal_pid=lambda pid, sig: False)
        assert cleanup.status is CleanupStatus.FAILED
        assert any(str(child) in s for s in cleanup.survivors)
    finally:
        tracker.stop()
        os.kill(child, signal.SIGKILL)
        assert_gone(child)


def test_unreadable_process_table_makes_cleanup_unverified():
    tracker = proc.DescendantTracker(999_999, table=lambda: None)
    tracker.poll()
    cleanup = proc.cleanup_after_exit(999_999, tracker, 0.1, group_alive=lambda pgid: False)
    assert cleanup.status is CleanupStatus.UNVERIFIED
    assert any("process table" in note for note in cleanup.notes)


def test_pid_reuse_is_not_mistaken_for_a_tracked_process():
    """A tracked (pid, start time) whose pid now belongs to another process is not signalled."""
    entries = [proc.ProcessEntry(pid=500, ppid=1, pgid=500, started="Mon Dec 21 10:00:00 2026")]
    tracker = proc.DescendantTracker(500, table=lambda: entries)
    tracker.poll()
    entries[:] = [proc.ProcessEntry(pid=500, ppid=1, pgid=777, started="Mon Dec 21 11:00:00 2026")]  # reused pid
    sent = []
    cleanup = proc.cleanup_after_exit(500, tracker, 0.1, group_alive=lambda pgid: False,
                                      signal_pid=lambda pid, sig: sent.append(pid) or True)
    assert sent == [] and cleanup.status is CleanupStatus.VERIFIED


# -- quiescence before hashing -----------------------------------------------------------------


def test_quiescence_detects_ongoing_writes(tmp_path):
    import threading

    target = tmp_path / "simulation" / "late.log"
    target.parent.mkdir()
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            with target.open("a") as f:
                f.write("x\n")
            time.sleep(0.05)

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        result = wait_for_quiescence(tmp_path, quiet_period_s=0.2, timeout_s=1.0)
    finally:
        stop.set()
        thread.join()
    assert not result.quiescent and "late.log" in result.detail
    assert wait_for_quiescence(tmp_path, quiet_period_s=0.2, timeout_s=2.0).quiescent


def test_integrity_requires_verified_cleanup_and_quiescence():
    ok = ProcessCleanup(status=CleanupStatus.VERIFIED, scope="s")
    failed = ProcessCleanup(status=CleanupStatus.FAILED, scope="s", survivors=("pid 1",))
    from v2v_experiment_manager.artifacts.quiescence import QuiescenceResult

    quiet, busy = QuiescenceResult(True, 0.1), QuiescenceResult(False, 1.0, "still changing")
    assert assess_integrity(ok, quiet, changed_during_hashing=False, quiet_period_s=0.1).status is IntegrityStatus.VERIFIED
    for cleanup, quiescence, changed in [(failed, quiet, False), (ok, busy, False), (ok, quiet, True), (None, quiet, False), (ok, None, False)]:
        assessment = assess_integrity(cleanup, quiescence, changed_during_hashing=changed, quiet_period_s=0.1)
        assert assessment.status is IntegrityStatus.UNVERIFIED and assessment.reasons
