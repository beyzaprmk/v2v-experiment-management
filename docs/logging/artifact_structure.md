# Run Directory Structure

This page describes the current behaviour, as of EM-FOUNDATION-002 on 2026-12-20. The source of
the layout is `src/v2v_experiment_manager/storage/layout.py`.

## Layout

```text
<storage.root>/experiments/<scenario_id>/<run_id>/
    run_manifest.json       manager: provenance, request, result, artifact index
    manager_events.jsonl    manager: lifecycle events (run.started, run.finished)
    stdout.log              raw: captured standard output of the executed process
    stderr.log              raw: captured standard error of the executed process
    artifacts.sha256        manager: integrity manifest (sha256sum format)
    simulation/             raw: the only directory given to the simulation ({output_dir})
        ...                 whatever the simulation writes, including its own manifest
    analysis/               derived: outputs computed later, kept apart from raw data
```

`storage.root` must be outside every Git repository (ARC §15). The CLI's configuration loader
enforces this only for the experiment manager's own work tree: it rejects a storage location
inside it. It does not check other repositories, such as the simulation repository.

## Separation rules

- The command placeholder `{output_dir}` is rendered as `<run_dir>/simulation`, created empty
  before execution. It is **not** the run directory.
- Previously `{output_dir}` was the run directory itself. The run directory already contains
  `run_manifest.json`, `stdout.log`, `stderr.log`, `manager_events.jsonl` and `analysis/` before
  the simulation starts. The simulation's uncommitted `scripts/run.sh` writes its own
  `run_manifest.json` into `--output-dir` and refuses a non-empty directory. Pointed at the run
  directory, it would therefore either refuse to run or, if that check were removed, replace the
  manager's manifest.
- The manager never writes into `simulation/`. Files written there are indexed with role
  `raw` and type `other`, by their path relative to the run directory (for example
  `simulation/run_manifest.json`). They are hashed but not renamed, parsed or interpreted.
- Only the top-level `run_manifest.json` and `artifacts.sha256` are excluded from the artifact
  index. A file of the same name inside `simulation/` is an ordinary raw artifact.
- Everything under `analysis/` is classified as `derived`.
- stdout and stderr stay at the top level because they are captured by the manager's process
  handling, not written by the simulation.

Verified by `tests/unit/test_storage.py::test_run_directory_structure_and_no_reuse` and
`tests/end_to_end/test_experiment_lifecycle.py::test_completed_run_is_fully_recorded`. In the
second test, a stand-in writes its own `run_manifest.json` into `simulation/`. Both manifests are
present afterwards, and both are verified intact.

## Unresolved decisions

1. **Integrity manifest name and format.** The implementation writes `artifacts.sha256`
   (`<sha256>  <relative path>` lines, checkable with `shasum -a 256 -c`). Task
   EM-FOUNDATION-002 sketched `integrity.json`. Changing the name or format changes a stored
   artifact format and needs a decision. It was not changed.
2. **Names and formats inside `simulation/`.** These are not defined; see
   `docs/architecture/contract_status.md`.
3. **Whether `simulation/` should be split further** (for example raw time series versus logs).
   This is deferred until the simulation's outputs are known.
