"""Process lifecycle shared by all subprocess-based backends (POSIX).

* explicit argument vector, never a shell;
* own session/process group, so the whole process tree can be signalled;
* descendants are tracked while the run is active (``DescendantTracker``), so a process that
  leaves the group (``setsid``) is still known and can be terminated;
* stdout/stderr streamed directly to files (not held in memory); existing files are never
  overwritten;
* wall-clock timeout with SIGTERM, then SIGKILL after a grace period;
* ``KeyboardInterrupt`` in the manager terminates the child before returning;
* **after every exit** (normal, failure, timeout, interrupt) the remaining members of the
  process group and every tracked descendant are terminated, and the result of that cleanup is
  verified and reported (``ProcessCleanup``). The leader's exit code is preserved.

A leader that exits is not evidence that the run's processes are gone. Only a cleanup with
status ``verified`` is.
"""

import contextlib
import logging
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from v2v_experiment_manager.domain.enums import CleanupStatus
from v2v_experiment_manager.domain.models import ProcessCleanup
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.utils.time import utc_now

log = logging.getLogger(__name__)

TRACK_INTERVAL_S = 0.1
_FINAL_WAIT_S = 5.0  # how long SIGKILLed processes are given to disappear


@dataclass(frozen=True)
class ProcessOutcome:
    return_code: int | None
    started_at: datetime
    ended_at: datetime
    duration_s: float
    timed_out: bool = False
    interrupted: bool = False
    launch_error: str | None = None
    cleanup: ProcessCleanup | None = None


# -- process table -----------------------------------------------------------------------------

ProcessKey = tuple[int, str]  # (pid, start time as reported by ps): identifies one process even if the pid is reused


@dataclass(frozen=True)
class ProcessEntry:
    pid: int
    ppid: int
    pgid: int
    started: str

    @property
    def key(self) -> ProcessKey:
        return (self.pid, self.started)


def read_process_table(ps: str = "ps") -> list[ProcessEntry] | None:
    """All processes visible to this user, or ``None`` if the table cannot be read."""
    try:
        completed = subprocess.run(
            [ps, "-A", "-o", "pid=,ppid=,pgid=,lstart="], capture_output=True, text=True, timeout=10, check=False,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    entries = []
    for line in completed.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) != 4:
            continue
        try:
            entries.append(ProcessEntry(int(parts[0]), int(parts[1]), int(parts[2]), " ".join(parts[3].split())))
        except ValueError:
            continue
    return entries


class DescendantTracker:
    """Records every process that descends from ``root_pid`` or belongs to its process group.

    Polls the process table every ``interval_s`` while the run is active. A process that is
    created and detached from its parent between two polls cannot be seen (documented
    limitation); everything that is seen is identified by (pid, start time), so a pid that is
    later reused by an unrelated process is never signalled.
    """

    def __init__(self, root_pid: int, *, interval_s: float = TRACK_INTERVAL_S,
                 table: Callable[[], list[ProcessEntry] | None] = read_process_table) -> None:
        self.root_pid = root_pid
        self.interval_s = interval_s
        self._table = table
        self.known: dict[ProcessKey, ProcessEntry] = {}
        self.failed_polls = 0
        self.polls = 0
        self._root_key: ProcessKey | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop, name=f"descendants-{root_pid}", daemon=True)

    def start(self) -> "DescendantTracker":
        self.poll()
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            self.poll()

    def poll(self) -> list[ProcessEntry] | None:
        table = self._table()
        with self._lock:
            self.polls += 1
            if table is None:
                self.failed_polls += 1
                return None
            present = {entry.key for entry in table}
            if self._root_key is None:
                self._root_key = next((e.key for e in table if e.pid == self.root_pid), None)
            # Parents are matched by (pid, start time) of processes that are still present, so
            # a reused pid is never taken for a process of the run.
            parents = {key[0] for key in self.known if key in present}
            changed = True
            while changed:  # transitive closure over parent links in this snapshot
                changed = False
                for entry in table:
                    if entry.key in self.known or entry.pid == os.getpid():
                        continue
                    is_root = entry.key == self._root_key
                    in_group = entry.pgid == self.root_pid and self._root_key is not None and self._root_key in present
                    if is_root or entry.ppid in parents or in_group:
                        self.known[entry.key] = entry
                        parents.add(entry.pid)
                        changed = True
            return table

    def alive(self) -> list[ProcessEntry] | None:
        """Tracked processes that still exist (same pid *and* start time), or ``None`` if unknown."""
        table = self.poll()
        if table is None:
            return None
        present = {entry.key for entry in table}
        with self._lock:
            return [entry for key, entry in self.known.items() if key in present]


# -- signalling --------------------------------------------------------------------------------


def _signal_group(pgid: int, sig: signal.Signals) -> bool:
    try:
        os.killpg(pgid, sig)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _signal_pid(pid: int, sig: signal.Signals) -> bool:
    try:
        os.kill(pid, sig)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def terminate_process_group(process: subprocess.Popen[bytes], grace_s: float) -> int:
    """SIGTERM the process group, escalate to SIGKILL after ``grace_s``; return the leader's exit code.

    The leader exiting is not enough: other members of the group (for example a child that
    ignores SIGTERM) are given the rest of the grace period and are then killed.
    """
    deadline = time.monotonic() + grace_s
    _signal_group(process.pid, signal.SIGTERM)
    try:
        return_code = process.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        log.warning("process group %s ignored SIGTERM for %.1f s; sending SIGKILL", process.pid, grace_s)
        _signal_group(process.pid, signal.SIGKILL)
        return process.wait()
    while _group_alive(process.pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _group_alive(process.pid):
        log.warning("members of process group %s survived SIGTERM for %.1f s; sending SIGKILL", process.pid, grace_s)
        _signal_group(process.pid, signal.SIGKILL)
    return return_code


@dataclass
class _CleanupLog:
    notes: list[str] = field(default_factory=list)
    signals: list[str] = field(default_factory=list)


def cleanup_after_exit(
    pgid: int,
    tracker: DescendantTracker | None,
    grace_s: float,
    *,
    signal_group: Callable[[int, signal.Signals], bool] = _signal_group,
    group_alive: Callable[[int], bool] = _group_alive,
    signal_pid: Callable[[int, signal.Signals], bool] = _signal_pid,
) -> ProcessCleanup:
    """Terminate whatever is left of a run after its leader has exited, and verify it is gone.

    Never raises; a second ``KeyboardInterrupt`` during cleanup is recorded and cleanup continues.
    """
    record = _CleanupLog()
    interrupted_again = False

    def leftovers() -> tuple[bool, list[ProcessEntry] | None]:
        alive = tracker.alive() if tracker is not None else []
        outside = None if alive is None else [p for p in alive if p.pgid != pgid]
        return group_alive(pgid), outside

    group_left, outside = leftovers()
    leftover_count = (1 if group_left else 0) + len(outside or [])
    if tracker is not None and outside is None:
        record.notes.append("process table could not be read; descendants outside the process group are unknown")
    for attempt, sig in enumerate((signal.SIGTERM, signal.SIGKILL)):
        if not group_left and not outside:
            break
        if group_left and signal_group(pgid, sig):
            record.signals.append(f"{sig.name} -> process group {pgid}")
        for entry in outside or []:
            if signal_pid(entry.pid, sig):
                record.signals.append(f"{sig.name} -> pid {entry.pid} (left process group {pgid})")
        deadline = time.monotonic() + (grace_s if attempt == 0 else _FINAL_WAIT_S)
        while True:
            try:
                group_left, outside = leftovers()
                if (not group_left and not outside) or time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
            except KeyboardInterrupt:
                interrupted_again = True
    if interrupted_again:
        record.notes.append("an additional interrupt was received during cleanup; cleanup was completed anyway")
    survivors = []
    if group_left:
        survivors.append(f"process group {pgid}")
    survivors += [f"pid {p.pid} (pgid {p.pgid}, started {p.started})" for p in outside or []]
    if tracker is not None and tracker.failed_polls:
        record.notes.append(f"{tracker.failed_polls} of {tracker.polls} process-table polls failed")
    if survivors:
        status = CleanupStatus.FAILED
    elif tracker is not None and (outside is None or tracker.failed_polls):
        status = CleanupStatus.UNVERIFIED
    else:
        status = CleanupStatus.VERIFIED
    if leftover_count:
        record.notes.append(f"{leftover_count} process(es) or process group(s) were still running after the main process exited")
    return ProcessCleanup(
        status=status,
        scope="local process group and tracked descendants",
        leftover_after_exit=leftover_count,
        signals=tuple(record.signals),
        survivors=tuple(survivors),
        notes=tuple(record.notes),
    )


# -- execution ---------------------------------------------------------------------------------


def run_process(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdout_path: Path,
    stderr_path: Path,
    timeout_s: float,
    grace_s: float,
    track_descendants: bool = True,
) -> ProcessOutcome:
    with contextlib.ExitStack() as files:
        try:
            stdout = files.enter_context(stdout_path.open("xb"))
            stderr = files.enter_context(stderr_path.open("xb"))
        except FileExistsError as exc:
            raise RunnerError(f"refusing to overwrite existing output file: {exc.filename}") from None
        started_at = utc_now()
        start = time.monotonic()
        try:
            process = subprocess.Popen(
                list(argv),
                cwd=cwd,
                env=dict(env),
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            message = f"could not start {argv[0]!r}: {exc.strerror or exc}"
            stderr.write(f"[experiment-manager] {message}\n".encode())
            cleanup = ProcessCleanup(status=CleanupStatus.VERIFIED, scope="no process was started")
            return ProcessOutcome(None, started_at, utc_now(), time.monotonic() - start, launch_error=message, cleanup=cleanup)

        tracker = DescendantTracker(process.pid).start() if track_descendants else None
        timed_out = interrupted = False
        try:
            try:
                return_code = process.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                log.warning("process %s exceeded timeout of %s s; terminating", process.pid, timeout_s)
                return_code = _shielded(lambda: terminate_process_group(process, grace_s), process)
            except KeyboardInterrupt:
                interrupted = True
                log.warning("interrupted; terminating process %s", process.pid)
                return_code = _shielded(lambda: terminate_process_group(process, grace_s), process)
            duration = time.monotonic() - start
            ended_at = utc_now()
            cleanup = cleanup_after_exit(process.pid, tracker, grace_s)
        finally:
            if tracker is not None:
                tracker.stop()
        if cleanup.status is not CleanupStatus.VERIFIED:
            log.warning("process cleanup of %s: %s (%s)", process.pid, cleanup.status, "; ".join(cleanup.survivors) or "-")
        return ProcessOutcome(return_code, started_at, ended_at, duration, timed_out, interrupted, cleanup=cleanup)


def _shielded(terminate: Callable[[], int], process: subprocess.Popen[bytes]) -> int:
    """Run ``terminate``; if a further Ctrl-C interrupts it, kill the group and keep waiting."""
    try:
        return terminate()
    except KeyboardInterrupt:
        log.warning("second interrupt during termination of %s; sending SIGKILL", process.pid)
        _signal_group(process.pid, signal.SIGKILL)
        while True:
            try:
                return process.wait()
            except KeyboardInterrupt:
                continue
