# Implementation Status

Status date: 2026-12-20 (task EM-FOUNDATION-002). This page records the current state of the
code. It takes precedence over `system_architecture.md`, which describes the *target*
architecture.

## Status labels

| Label | Meaning |
|---|---|
| **Implemented** | Code exists, is used, and its documented behaviour is exercised by automated tests. |
| **Partially implemented** | Some of the responsibilities in the ARC exist; the gaps are listed. |
| **Planned** | Described in the ARC or PROJECT_SCOPE; no code exists. Can start when scheduled. |
| **Blocked** | Cannot start until an external decision or input is available (named in the row). |
| **Verified** | Applies to a behaviour, not to a module: an automated test demonstrated it. It is always qualified by *what it was verified against*. |

All verification so far is **software verification of the experiment manager**. It used
stand-in scripts, temporary Git repositories and a fake `docker` executable. No test has executed
the V2V simulation, a real container, SUMO or OMNeT++. Nothing here is evidence about the
validity of the simulation model.

## Modules

| Module (`src/v2v_experiment_manager/`) | Status | Notes |
|---|---|---|
| `config/` | Implemented | Layered YAML, `${VAR}` expansion, typed models, command templates. |
| `domain/` | Implemented | Scenario, `RunSpec`, `RunResult` and enums. There is no Experiment, Repetition or Campaign entity (see `docs/experiment-management/domain_model_proposal.md`). |
| `scenario/` | Partially implemented | Loads and validates a scenario YAML file. There is no scenario catalogue, no version history and no generation (ARC §3.3). |
| `runner/` | Implemented | Local and Docker backends behind one protocol; the factory is the only place that chooses the backend. The ARC's `runner/models.py` is `domain/models.py`, and `runner/environment.py` is `provenance/environment.py`. The Docker backend is verified against a fake `docker` executable only. See `runner_architecture.md`. |
| `orchestration/` | Implemented | `RunCoordinator` sequences one run. Unexpected exceptions are recorded as `failed` or `interrupted` (added in this task). |
| `manifest/` | Implemented | Models and an atomic, contract-validated writer. Validation lives in `contracts/registry.py`, not in `manifest/validator.py`. The manifest has no Experiment ID, although ARC §5.1 requires one (blocked on the domain decision). |
| `provenance/` | Implemented | Git state of both repositories (commit, dirty flag, diff hash, remote URL without credentials), platform and tool versions. |
| `artifacts/` | Implemented | SHA-256 index of the run directory, the `artifacts.sha256` integrity manifest and verification. |
| `eventlog/` | Implemented | JSONL writer and reader for manager lifecycle events. The ARC places this at `logging/`; that package does not exist. |
| `storage/` | Implemented | External data root and run directory layout (see `docs/logging/artifact_structure.md`). |
| `database/` | Implemented | SQLAlchemy models, one Alembic migration (`0001`), repository and unit of work. |
| `archive/` | Implemented | Run archives (`run_archive.py`) and SQLite backup, verification and restore through the online backup API (`backup.py`). The ARC's `manager.py`, `checksums.py`, `restore.py` and `integrity.py` are combined into these two files. |
| `verification/` | Partially implemented | Requirement and test catalogue, JUnit import, traceability matrix. There is no test executor, no assertion library and no results module (ARC §10.2–10.5). |
| `reporting/` | Partially implemented | `run_report.py` (Markdown report of one run). Experiment, statistical and comparison reports and figures are Planned. Measurement content is Blocked. |
| `analysis/` | Partially implemented | `descriptive.py` (descriptive statistics with missing-data accounting) is tested, but no application code uses it yet. |
| `assessment/` | Partially implemented | Record models only (`models.py`), stored through `persistence.py`. There are no tests and no algorithms. Credibility, uncertainty and sensitivity algorithms are out of scope. |
| `metrics/` | Blocked | The catalogue model exists; the catalogue is empty. Blocked on the measurement contract (`contract_status.md`). |
| `collector/` | Blocked | An intentionally empty package. Blocked on the measurement contract. |
| `contracts/` | Implemented | Four manager-owned schemas. No cross-repository schema exists (by decision). |
| `cli/` | Implemented | Delegates to the modules above. It now disposes every database engine it creates (fixed in this task). |

## Behaviours verified by automated tests (stand-ins only)

| Behaviour | Test evidence |
|---|---|
| A non-zero exit, a kill by signal or a launch failure → `failed`, with the exit code kept | `tests/integration/test_local_runner.py` |
| Timeout → `timed_out`; the process group gets SIGTERM, then SIGKILL | `test_timeout_is_reported_as_timed_out`, `test_sigterm_ignoring_leader_is_killed` |
| Grandchildren are terminated, including ones that ignore SIGTERM after the leader exits | `test_termination_reaches_grandchildren`, `test_sigterm_ignoring_group_member_is_killed_after_leader_exits` |
| An interrupt (Ctrl-C) terminates the child → `interrupted` | `test_interrupt_terminates_child_and_reports_interrupted` |
| stdout and stderr are streamed to files and never overwritten | `test_success_captures_output_and_duration`, `test_existing_output_is_never_overwritten` |
| Manifest written before execution and finalised atomically; artifacts indexed and hashed | `tests/end_to_end/test_experiment_lifecycle.py::test_completed_run_is_fully_recorded` |
| Failed and timed-out runs keep their manifest, artifacts and database row | `test_failed_and_timed_out_runs_remain_traceable` |
| An unexpected exception never leaves a run `running` | `test_unexpected_runner_exception_leaves_a_failed_record`, `test_failure_after_execution_is_not_reported_as_completed`, `test_interrupt_during_finalization_is_recorded_as_interrupted` |
| The simulation's files cannot replace the manager's manifest | `test_completed_run_is_fully_recorded` (the stand-in writes its own `run_manifest.json` in `simulation/`) |
| A dirty simulation repository blocks the run | `test_dirty_simulation_repository_blocks_run` |
| The CLI disposes the database engines it creates | `test_cli_disposes_every_database_engine` |
| Docker: mount checks, path translation, argv, environment, timeout note | `tests/integration/test_docker_runner.py` (**fake `docker` executable**) |

## Not verified

- Execution of the real simulation (`v2v-platooning-simulation/scripts/run.sh`), in any backend.
- Any behaviour inside a real Docker container, including termination of the process inside
  the container (`runner_architecture.md`, "Known limitations").
- NFR-11 (reproducible analysis): no analysis pipeline exists.

## Known inconsistencies between documents (open)

- The ARC (§18, NFR-01) names Docker on Ubuntu 24.04 and native **Linux** as the execution
  environments. PROJECT_SCOPE §5 says the application should initially run on **macOS**. The
  manager is tested on macOS. Native execution of the simulation on macOS has not been
  checked, because SUMO and OMNeT++ are not installed on the host.
- The ARC (§15) names a "SHA-256 manifest" for integrity information. The implementation writes
  `artifacts.sha256` in `sha256sum` format. Task EM-FOUNDATION-002 sketched `integrity.json`.
  The name and format were not changed (see the list of unresolved decisions in
  `docs/logging/artifact_structure.md`).
