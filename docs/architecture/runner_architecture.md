# Runner and Run Lifecycle

This page describes the current behaviour, as audited in EM-FOUNDATION-002 on 2026-12-20.

## Separation of responsibilities

| Layer | File | Responsibility |
|---|---|---|
| Orchestration | `orchestration/coordinator.py` | Validates inputs, checks provenance, creates the run directory, writes the manifest, registers the run in SQLite, calls the runner, indexes artifacts and finalises the manifest and database. Knows nothing about Docker or processes. |
| Backend protocol | `runner/protocol.py` | `SimulationRunner`: `check`, `describe`, `process_path`, `process_environment`, `execute(RunSpec) -> RunResult`. Also `result_from_outcome`, which maps every backend's outcome to a status the same way. |
| Backend selection | `runner/factory.py` | The only place that maps `execution.backend` to an implementation. |
| Backends | `runner/local.py`, `runner/docker.py` | Translate a `RunSpec` into a process invocation. |
| Process lifecycle | `runner/process.py` | Explicit argv without a shell, its own session (process group), stdout and stderr streamed to files opened with `xb` (never overwritten), timeout, SIGTERM then SIGKILL, Ctrl-C handling. |

## Status mapping (`result_from_outcome`)

| Process outcome | Status | `failure_reason` |
|---|---|---|
| Could not be started | `failed`, `return_code` null | `could not start ...` (also written to `stderr.log`) |
| Timeout | `timed_out` | `timed out after <timeout_s> s` |
| Interrupted (Ctrl-C in the manager) | `interrupted` | `interrupted by the experiment manager` |
| Exit code 0 | `completed` | none |
| Killed by a signal | `failed` | `terminated by signal N` |
| Any other exit code | `failed` | `exit code N` |

A `completed` status means only that the process exited with code 0. It does not mean the
simulation produced valid results. No output contract exists yet that could be checked.

## Lifecycle and persistence

1. Inputs are validated and the simulation's Git state is checked. A dirty or unidentifiable
   tree is refused unless `simulation.allow_dirty` is set. Nothing is created on disk before this step.
2. The run directory is created. It is never reused.
3. `run_manifest.json` is written with status `running` **before** execution, then the run is registered in SQLite.
4. The runner executes. `manager_events.jsonl` receives `run.started` and `run.finished`.
5. Artifacts are indexed and `artifacts.sha256` is written. The manifest is atomically replaced
   with the final status, result and artifact index, and the final state is recorded in SQLite.

**Failure during the lifecycle (corrected in this task).** Previously, an exception that was not
a `RunnerError` left the run `running` forever, in both the manifest and the database. Examples are
a backend bug, an unreadable output file during indexing, or Ctrl-C during finalisation. The
coordinator now records a terminal state and re-raises the exception:

- `KeyboardInterrupt` → `interrupted`; any other exception → `failed`.
- A process result that was already obtained keeps its facts (return code, times). If it was
  `completed`, it becomes `failed`, because its evidence was not fully recorded.
- `failure_reason` contains `experiment manager error: <type>: <message>`.
- A manifest that finalisation had already written is not overwritten. The database is updated
  only if its row is not already terminal.
- The artifact index is empty and `artifacts.sha256` may be missing for such a run. In that
  case `v2v-em artifacts verify` fails with `integrity manifest not found` (exit code 2); it
  never reports the run as intact.

This recording is best effort. If the manifest or database cannot be written either (for
example, a full disk), the failure is logged and the original exception still propagates.

## Process termination (corrected in this task)

`terminate_process_group` sends SIGTERM to the whole process group and waits up to
`terminate_grace_s` for the leader. Previously it returned as soon as the **leader** exited, so a
child that ignored SIGTERM stayed alive as an orphan. It now also waits, for the rest of the
grace period, for the other group members, and then sends SIGKILL to the group. The return value
is still the leader's exit code.

The tests now signal only after the stand-in reports that it is ready, and they check that the
process is gone with a deadline instead of a fixed sleep. The earlier tests depended on
interpreter start-up time: under parallel load they failed in 23 of 24 runs. The new tests passed
18 of 18 runs under the same load.

## Known limitations

1. **Docker: terminating the client does not terminate the process in the container.** On
   timeout or interrupt the `docker exec` *client* process is terminated. Docker does not forward
   this to the process started inside the container, which may keep running and keep writing
   into the mounted run directory. The `RunResult.failure_reason` of such runs ends with *"the
   docker exec client was terminated; the process inside the container may still be running"*.
   This limitation is **not solved**: no test has been run against a real container, and this
   repository does not manage containers. Possible remedies, such as
   `docker exec <c> kill <pid>` or `docker exec --init`, need a decision and a real-container test.
2. **Processes left over after a normal exit.** When the leader exits with any code without a
   timeout, other members of its process group are not terminated. A simulation that leaves a
   background process running (for example, a SUMO instance started by Veins'
   `TraCIScenarioManagerForker`) could keep writing after the artifact index has been
   computed. Whether the manager should terminate the group after a normal exit is an open
   decision.
3. **A second Ctrl-C during termination** interrupts the wait in `terminate_process_group`. The
   abort handling still records `interrupted`, but the child may not have been killed.
4. **The Docker backend is verified only against a fake `docker` executable**
   (`tests/integration/test_docker_runner.py`).
5. **`completed` is based on the exit code alone** (see above). `scripts/run.sh` in the
   simulation repository also returns 3 when no `.sca` file was written, but that script is
   uncommitted and has not been run.
