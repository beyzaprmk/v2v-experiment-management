"""Process lifecycle shared by all subprocess-based backends (POSIX).

* explicit argument vector, never a shell;
* own session/process group, so the whole process tree can be terminated;
* stdout/stderr streamed directly to files (not held in memory); existing files are never
  overwritten;
* wall-clock timeout with SIGTERM, then SIGKILL after a grace period;
* ``KeyboardInterrupt`` in the manager terminates the child before returning.
"""

import contextlib
import logging
import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.utils.time import utc_now

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessOutcome:
    return_code: int | None
    started_at: datetime
    ended_at: datetime
    duration_s: float
    timed_out: bool = False
    interrupted: bool = False
    launch_error: str | None = None


def _signal_group(process: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, sig)


def _group_alive(process: subprocess.Popen[bytes]) -> bool:
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def terminate_process_group(process: subprocess.Popen[bytes], grace_s: float) -> int:
    """SIGTERM the process group, escalate to SIGKILL after ``grace_s``; return the leader's exit code.

    The leader exiting is not enough: other members of the group (for example a child that
    ignores SIGTERM) are given the rest of the grace period and are then killed.
    """
    deadline = time.monotonic() + grace_s
    _signal_group(process, signal.SIGTERM)
    try:
        return_code = process.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        log.warning("process group %s ignored SIGTERM for %.1f s; sending SIGKILL", process.pid, grace_s)
        _signal_group(process, signal.SIGKILL)
        return process.wait()
    while _group_alive(process) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _group_alive(process):
        log.warning("members of process group %s survived SIGTERM for %.1f s; sending SIGKILL", process.pid, grace_s)
        _signal_group(process, signal.SIGKILL)
    return return_code


def run_process(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdout_path: Path,
    stderr_path: Path,
    timeout_s: float,
    grace_s: float,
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
            return ProcessOutcome(None, started_at, utc_now(), time.monotonic() - start, launch_error=message)

        timed_out = interrupted = False
        try:
            return_code = process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            log.warning("process %s exceeded timeout of %s s; terminating", process.pid, timeout_s)
            return_code = terminate_process_group(process, grace_s)
        except KeyboardInterrupt:
            interrupted = True
            log.warning("interrupted; terminating process %s", process.pid)
            return_code = terminate_process_group(process, grace_s)
        duration = time.monotonic() - start
        return ProcessOutcome(return_code, started_at, utc_now(), duration, timed_out, interrupted)
