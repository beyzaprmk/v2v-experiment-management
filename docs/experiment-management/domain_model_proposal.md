# Domain Model: Experiment, Scenario, Run, Repetition, Campaign

**Status: PROPOSAL. Not implemented. Needs approval before any code or migration.**
Prepared in EM-FOUNDATION-002 on 2026-12-20. Field names below show relationships only. They are
not a schema, and no new mandatory field is proposed without the requirement named next to it.

## 1. What exists today

| Concept | Current representation | Assessment |
|---|---|---|
| Scenario | `ExperimentScenario` (YAML file) → `scenarios` table, **one row per `scenario_id`** | A reusable specification exists. The row is overwritten when the YAML changes (`upsert_scenario`), even when `configuration_version` is unchanged, so the table holds only the latest definition. The exact definition used by each run is preserved in `run_configurations` and in the manifest, so runs stay traceable. |
| Run | `RunSpec`/`RunResult` → `runs` table, `run_manifest.json` | Adequate: one execution, a unique ID, a full lifecycle and provenance. |
| Experiment | **none** | Missing. PROJECT_SCOPE §2.1 requires experiment definitions; ARC §5.1 requires an Experiment ID in the manifest; ARC §8.1 lists an Experiments entity. |
| Repetition | **only the seed** on a run | Missing. Nothing records that several runs are repetitions of the same configuration, or how many were planned. |
| Campaign | **none** | Missing. There is no grouping of experiments. |

Consequences of the gaps:
- A report cannot list "the runs of experiment X" or "the failed and excluded repetitions"
  (PROJECT_SCOPE §2.7).
- A multi-seed comparison cannot tell that its runs used the same scenario version
  (PROJECT_SCOPE §2.6).
- The manifest does not meet ARC §5.1 (Experiment ID).

## 2. Proposed relationships

```text
Campaign (optional) 1 ── * Experiment
Experiment          * ── 1 ScenarioVersion      (an experiment pins one exact scenario definition)
Scenario            1 ── * ScenarioVersion      (immutable; identified by content hash)
Experiment          1 ── * Repetition           (planned: index + seed)
Repetition          1 ── * Run                  (attempts; a retry is a new run, never a reuse)
```

Definitions:
- **Scenario**: a reusable specification, identified by `scenario_id` (PROJECT_SCOPE §2.2).
- **ScenarioVersion**: an immutable snapshot of a scenario definition. Today's
  `run_configurations.scenario_definition` already stores this content per run. The proposal
  makes it addressable: `scenario_id` + `source_sha256`, with the declared
  `configuration_version` recorded as a label. A changed file with an unchanged version label
  becomes a new version instead of silently replacing the old one (ARC §3.3).
- **Experiment**: a planned investigation that pins one scenario version, a configuration
  reference, parameter values (with overrides) and a repetition plan. It is defined in YAML,
  like scenarios.
- **Repetition**: one planned execution slot of an experiment: `(experiment_id,
  repetition_index, seed)`. It exists before any run.
- **Run**: one attempt to execute a repetition, as today. Failed attempts stay recorded; a retry
  creates a new run linked to the same repetition.
- **Campaign**: a named set of experiments compared under one declared methodology. It is
  optional and only a grouping: no scheduler.

## 3. Example (illustrative; field names and values are placeholders, not project data)

```yaml
# experiments/EXP-PLATOON-SIZE.yaml (hypothetical)
experiment_id: EXP-PLATOON-SIZE
objective: "<text to be written by the experiment owner>"
scenario: {scenario_id: SCN-007, source_sha256: "<hash of the scenario file used>"}
parameters: {platoon_size: 4}
repetitions:
  seeds: [0, 1, 2, 3, 4]        # five repetitions; index = position
```

Resulting records:

```text
Experiment EXP-PLATOON-SIZE ─ ScenarioVersion (SCN-007, sha256 ab12…)
  Repetition 0 (seed 0) ─ run-…-1a2b (completed)
  Repetition 1 (seed 1) ─ run-…-3c4d (failed, exit code 3)
                        └ run-…-5e6f (completed)       retry, same repetition
  Repetition 2 (seed 2) ─ (not executed)                visible as missing, never silently absent
  …
```

A campaign `CMP-SIZE-SWEEP` could group `EXP-PLATOON-SIZE-4`, `-7` and `-10`, matching the
platoon sizes 4/7/10 of the simulation's SCN-007. Its comparison would be valid only because all
three experiments pin the same scenario version except for the declared independent variable.

## 4. Missing capabilities (for later tasks, each needing approval)

1. An experiment definition file and model, and `experiment_id` in `RunSpec`, the manifest and `runs`.
2. Immutable scenario versions, replacing the overwrite in `upsert_scenario`. This needs a migration.
3. Repetition records, with run-to-repetition links and retry semantics.
4. Reporting per experiment: planned, executed, failed and excluded repetitions.
5. Campaign grouping. Last, and only if a concrete comparison requires it.

Out of scope for all of these: a scheduler, parallel execution, and statistical campaign analysis.

## 5. Decisions needed

- Is a Run allowed without an Experiment (ad-hoc runs, as today), or must every run belong to one?
- Is a retry a new Run of the same Repetition (as proposed), or a new Repetition?
- Is a scenario version identified by content hash, by the declared `configuration_version`, or by both (a mismatch is an error)?
- Do experiment and campaign IDs share the identifier rules of scenario and run IDs (`utils/ids.py`)?
- Does the simulation's scenario ID (`SCN-001`…) equal the manager's `scenario_id`? This is an open item in `contract_status.md`.
