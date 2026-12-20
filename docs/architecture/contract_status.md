# Contract Status

Audit date: 2026-12-20; updated in EM-FOUNDATION-002 (same day). This page records which data contracts are confirmed and which are not.
Change it only through a reviewed commit. Do not add a schema for a contract this page lists as
unresolved until that decision has been made in both repositories.

## 1. Contracts owned by the experiment manager

`src/v2v_experiment_manager/contracts/schemas/v1/` holds these contracts. The experiment manager
both writes and reads them. None of them crosses the repository boundary, and the simulation
must not be required to produce them.

| Contract | Source of the field set | Notes |
|---|---|---|
| `run_request` | ARC section 4.2 (`RunSpec`) | Internal execution request. |
| `run_result` | ARC section 4.2 (`RunResult`) | Status values follow the run states in ARC section 14.2. `CREATED` and `RUNNING` are manifest-only. |
| `run_manifest` | ARC section 5.1 | Written by the manager into the run directory. |
| `simulation_event` | ARC section 7.1 (field list) | Used only for events that the manager writes. The `severity` values and the identifier patterns are manager choices, not taken from the ARC. The simulation is **not** confirmed to emit this format. |

## 2. Cross-repository contracts (simulation to manager)

| Contract | Status | Evidence |
|---|---|---|
| `interfaces/experiment_config.schema.json` (simulation repository) | **undefined** | The file is 0 bytes at simulation commit `c975431`. |
| `interfaces/simulation_result.schema.json` (simulation repository) | **undefined** | The file is 0 bytes at simulation commit `c975431`. |
| Measurement files (vehicle, network, controller, safety, FSM) | **undefined** | The simulation produces no measurement output at `c975431`. |

Removed on 2026-12-20: the `vehicle_measurement` and `network_measurement` schemas (CSV rows),
the CSV collector, the CSV file names in the storage layout and artifact types, and the
draft metric definitions that depended on them. No simulation commit or document defines any
of these, so they were speculative.

### Observed, but not a contract

The simulation's uncommitted `scripts/run.sh` (working tree on top of `c975431`) describes:

- arguments `--scenario <id>`, `--seed <N>`, `--output-dir <dir>`
- exit status: 0 on success, 1 on usage or environment errors, 3 when no `.sca` file was
  written, otherwise the `opp_run` status
- outputs: `*.vec`, `*.sca` (OMNeT++ result files), `omnetpp.log`, `sumo.log`,
  `sumo-error.log`, `run_manifest.json`

This interface is uncommitted, unversioned and unexecuted, because no toolchain is installed on
the host. Build nothing on it until the simulation repository commits and versions it.

## 3. Unresolved decisions

1. **Ownership and versioning of the cross-repository contract.** Decide whether the
   simulation's `interfaces/` schemas are authoritative, how the version is declared, and how
   the manager pins the version it supports.
2. **Measurement output format.** `run.sh` produces OMNeT++ `.vec`/`.sca`. ARC section 15 expects
   CSV for time series and JSONL for events. Decide whether the simulation exports CSV/JSONL or
   the manager converts `.vec`/`.sca`, and where that conversion lives.
3. **Measurement field definitions.** Decide the fields, units, reference frames (for example
   bumper-to-bumper or centre-to-centre gap), identifiers and sign conventions. These depend
   on the Plexe build-or-replace decision recorded in the simulation repository.
4. ~~**`run_manifest.json` name collision.**~~ **Resolved on the manager side
   (EM-FOUNDATION-002):** `{output_dir}` is now the empty `simulation/` sub-directory of the run
   directory, so nothing the simulation writes can replace the manager's files. See
   `docs/logging/artifact_structure.md`. The simulation's own files are kept unchanged as raw
   artifacts.
5. **Seed semantics.** `run.sh` maps `--seed N` to the OMNeT++ repetition and the SUMO seed.
   The manager's `seed` field must be agreed to mean the same thing.
6. **Scenario identifiers.** The simulation uses `SCN-001`…`SCN-007`. Decide whether manager
   scenario IDs are the same identifiers or a separate namespace that maps to them.
7. **Metric definitions** (ARC section 9). These are blocked by decisions 2 and 3: the PDR
   receiver population, the layer at which latency timestamps are taken, the jitter definition
   and the string-stability input, output and frequency range.
8. ~~**Submodule integration.**~~ **Withdrawn (EM-FOUNDATION-002):** a Git submodule is not
   required. The repositories are independent, and the simulation location is configured
   (`simulation.repository_path`). Provenance is the commit SHA and working-tree state recorded
   per run. Remaining: the experiment manager repository has no commit, so its own provenance is
   recorded as unverified (`provenance.manager`).

## 4. Information needed before measurement ingestion can start

The collector stays unimplemented, and the metric catalogue stays empty, until the simulation
repository provides **committed and versioned** answers to the following. This list asks
questions only; it does not propose values.

**A. Identity and versioning of the output contract**
1. The contract version, and where it is declared (a file in `simulation/`, or a field in each file).
2. Which simulation commit first produces outputs under that version.
3. The compatibility rule: what counts as a breaking change.

**B. Inventory of output files** (per scenario, inside `--output-dir`)
4. The exact file names or name patterns, and which files are always produced and which are optional.
5. The format of each file. `run.sh` lists OMNeT++ `.vec`/`.sca`, `omnetpp.log`, `sumo.log`,
   `sumo-error.log` and `run_manifest.json`. Are CSV or JSONL exports produced as well
   (ARC §15)? If not, which side converts `.vec`/`.sca`, and with which tool and version?
6. The structure of the simulation's own `run_manifest.json`: its fields and their meaning, as
   far as the manager should read it.

**C. Field definitions** (per measurement file or OMNeT++ vector or scalar name)
7. The field or vector name, its meaning, its unit, and its data type.
8. The time base. Is it simulation time, and is it in seconds? At which point is each timestamp
   taken (application or MAC layer)?
9. Identifiers: the vehicle ID scheme, whether it is stable between SUMO and OMNeT++, the message
   and sequence identifiers, and whether one ID links the transmission and reception of the same
   message.
10. Reference frames and sign conventions, for example for position, gap (bumper-to-bumper or
    centre-to-centre) and relative speed.
11. How missing or absent values are represented. How a *non-reception* is recorded: explicitly,
    or only implicitly through a sequence gap.
12. The sampling interval or event trigger for each time series.

**D. Run semantics**
13. The meaning of `--seed`. `run.sh` uses it as the OMNeT++ repetition and the SUMO seed.
14. The exit codes. `run.sh` uses 0 for success, 1 for a usage or environment error, 3 for no
    `.sca` written, and otherwise the `opp_run` status. Are these final? Does exit code 0
    guarantee that all mandatory files exist?
15. The scenario identifiers (`SCN-001`…`SCN-007`), and how parameters such as the platoon size
    are passed. Today they are not passed: `run.sh` takes only `--scenario`, `--seed` and `--output-dir`.

**E. Evidence**
16. A real output directory from an actual run, committed or archived as a reference fixture,
    together with the simulation commit that produced it. The manager's ingestion tests must use
    this fixture, not invented data (PROJECT_SCOPE §8).

Until A, B, C and E exist for a given file, no schema, collector or metric may be written for it.
