# Manager–Simulation Integration Contract

**Document ID:** MSC-IC-001  
**Contract Version:** 1.0.0  
**Status:** Finalized (Manager-side v1.0.0 ready for Simulation integration)  
**Reference Methodology:** NASA-STD-7009B  
**Scope:** V2V Experiment Management and V2V Platooning Simulation

---

## 1. Purpose

Defines the stable, explicit integration interface between the V2V Experiment Management system (Manager) and the V2V Platooning Simulation system (Simulation):

1. **Execution Contract** (`src/contracts/schemas/integration_v1/execution_request.schema.json`)
2. **Telemetry Contract** (`src/contracts/schemas/integration_v1/telemetry_event.schema.json`, `vehicle_telemetry_csv.schema.json`)
3. **Manifest Contract** (`src/contracts/schemas/integration_v1/simulation_manifest.schema.json`)

## 2. Responsibilities & Ownership

- **Manager** generates and owns `run_id`, resolves output directories, captures config/environment snapshots, monitors execution, validates the simulation manifest & artifacts, computes metrics, executes requirement-based verification, persists metadata in SQLite, and manages backups/assessments.
- **Simulation** consumes Manager's `run_id` and `output_dir`, executes the scenario, preserves native OMNeT++ (`.vec`, `.sca`, `.vci`) and SUMO logs, emits structured JSONL events and CSV telemetry where implemented, writes `<run_directory>/simulation/run_manifest.json`, and never connects to Manager's SQLite database.
- Execution status (`RunStatus`) and behavioral verification outcome (`VerificationOutcome`) remain strictly separate.
- Missing or unavailable measurements MUST NOT be fabricated as numeric zero.

## 3. Versioning

Initial integration contract version: `1.0.0`.
- Major version mismatch MUST be rejected.
- Minor versions allow backward-compatible optional fields.
- Patch versions cover clarifications and fixes.

## 4. Implementation Status in Manager (`v2v-experiment-management`)

- **Phase 1 (Contract Finalization)**: JSON Schemas implemented under `src/contracts/schemas/integration_v1/`.
- **Phase 2 (Manager Integration)**: Validator & ingestion checks implemented in `src/contracts/integration.py`, wired into `RunCoordinator._finalize()`, and covered by `tests/integration/test_msc_ic_001_contract.py`.
- **Phase 3+ (Simulation Integration)**: Owned by the independent simulation repository (`v2v-platooning-simulation`).
