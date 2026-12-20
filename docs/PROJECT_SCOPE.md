# V2V Experiment Management — Project Scope and Engineering Rules

**Repository:** `v2v-experiment-management`  
**Purpose:** Experiment definition, execution management, reproducibility, measurement collection, analysis and reporting.

## 1. Project Purpose

This repository provides the experiment-management layer for the V2V Platooning Simulation project.

It must make simulation experiments systematic, traceable, reproducible and suitable for engineering evaluation.

It does not implement vehicle dynamics, CACC controllers, V2V protocols or platoon maneuver logic.

It manages experiments that are executed by the independent simulation repository.

## 2. Core Responsibilities

### 2.1 Experiment definition

The application must support structured experiment definitions containing the information required to identify and reproduce an experiment.

The experiment definition should support:

- Experiment identifier.
- Experiment name and objective.
- Scenario reference.
- Configuration reference.
- Parameter values and units.
- Simulation duration.
- Random seed information.
- Repetition information.
- Expected measurements.
- Verification criteria.
- Relevant software and configuration versions.

Fields must be defined through an explicit data model. Do not invent mandatory fields without a requirement.

### 2.2 Scenario management

The application must manage the experiment scenario catalogue.

A scenario record should make it possible to identify:

- Scenario identifier.
- Scenario purpose.
- Initial conditions.
- Independent variables.
- Controlled variables.
- Perturbations.
- Expected behavior.
- Measurements.
- Acceptance criteria.

Scenario definitions must be distinguishable from actual simulation runs.

A scenario is a reusable experiment specification. A run is one execution of that specification.

### 2.3 Execution management

The application must manage the lifecycle of simulation runs.

Required responsibilities:

- Prepare an execution from an experiment definition.
- Resolve its configuration and input files.
- Record the execution identity.
- Invoke the simulation through a defined execution interface.
- Capture standard output and standard error.
- Record start and finish information.
- Record the process exit code.
- Distinguish successful, failed, interrupted and invalid executions.
- Preserve execution logs.
- Prevent a failed simulation from being reported as successful.

The application must not duplicate the simulation's internal execution logic.

The initial execution backend should support the existing Ubuntu Docker environment. It must not assume that the container can receive new mounts through `docker exec`.

Container creation, image construction and Docker infrastructure management are not responsibilities of this repository unless explicitly assigned.

### 2.4 Result and measurement management

The application must collect and organize simulation outputs.

Expected categories include:

- Communication measurements.
- Vehicle and control measurements.
- Platoon measurements.
- Maneuver and FSM event records.
- Simulation execution logs.
- Validation results.

The application must preserve raw results. Derived and aggregated results must remain distinguishable from original measurements.

Do not fabricate missing measurement values.

### 2.5 Logging

The system must maintain structured records for:

- Experiment creation and modification.
- Run creation.
- Execution start and completion.
- Execution failures.
- Configuration and input references.
- Output generation.
- Validation results.
- Analysis and report generation.

JSONL is suitable for event-oriented logs. CSV is suitable for tabular time-series measurements. Use these formats where they fit the actual data.

Do not force every record into one format.

### 2.6 Result analysis

The application must support analysis of experiment results, including:

- Descriptive statistics.
- Multi-run comparisons.
- Multi-seed analysis.
- Communication performance analysis.
- Control and safety metric analysis.
- Threshold and acceptance-criterion evaluation.
- Identification of failed or incomplete runs.

Statistical calculations must use documented definitions and clearly identify the input runs.

Do not mix incompatible configurations or scenario versions in the same comparison without explicitly declaring the comparison methodology.

### 2.7 Reporting

The application must produce traceable experiment reports.

A report should document:

- Experiment objective.
- Scenario and configuration.
- Parameter values.
- Software versions.
- Run identifiers.
- Random seeds.
- Execution status.
- Measurements and statistical summaries.
- Verification results.
- Failed or excluded runs.
- Interpretation and limitations.
- References to raw output artifacts.

Reports must distinguish measured results, calculated results and engineering interpretation.

### 2.8 Reproducibility and artifact integrity

The system must retain sufficient provenance to reproduce and audit experiments.

Where available, record:

- Git commit identifiers.
- Repository revisions.
- Scenario and configuration versions.
- Toolchain versions.
- Random seeds.
- Input artifact hashes.
- Output artifact hashes.
- Execution commands.
- Execution environment information.

SHA-256 can be used for artifact integrity verification.

Do not claim an experiment is reproducible if required inputs or environment information are missing.

## 3. Architecture Boundaries

This repository owns:

- Experiment domain models.
- Experiment and scenario metadata.
- Experiment configuration validation.
- Run lifecycle management.
- Execution backend interfaces.
- Simulation process invocation.
- Execution logging.
- Artifact registration and integrity checks.
- Measurement ingestion.
- Result analysis.
- Report generation.
- Tests for experiment-management functionality.

This repository does NOT own:

- SUMO vehicle and road network models.
- OMNeT++ network models.
- Veins modules.
- Plexe controllers.
- C++ simulation modules.
- CAM/DENM implementation.
- Platoon FSM implementation.
- Vehicle behavior or control algorithms.
- Simulation-specific physical parameter calculations.

Do not copy simulation implementation files into this repository.

## 4. Integration Contract

The two repositories must remain independently maintainable.

Integration must use explicit, versioned contracts.

Before defining a schema:

1. Inspect the actual simulation output.
2. Identify the actual fields and their meaning.
3. Agree on units, timestamps and identifiers.
4. Define the producer and consumer.
5. Define required and optional fields.
6. Define compatibility and schema versioning.
7. Add validation tests.

Potential contract categories:

- Experiment configuration.
- Execution request.
- Execution result.
- Measurement records.
- Event records.
- Artifact manifest.

These are contract categories, not permission to invent arbitrary schemas.

Do not create example schemas based on unrelated third-party fixtures.

Do not use a Swagger/Petstore schema as project data.

## 5. Technology Constraints

The current project uses Python 3.12.

Existing dependencies must be inspected before adding new ones.

Use:

- Pydantic or equivalent validated domain models where justified.
- JSON Schema for explicit cross-repository data contracts.
- SQLite for local experiment metadata where appropriate.
- JSONL for structured event logs.
- CSV for tabular measurements.
- YAML or JSON for human-maintainable configurations.
- pytest for automated tests.
- SHA-256 for artifact integrity.

Do not add a database server, web framework, message broker or distributed execution platform unless a documented requirement justifies it.

The application should initially run independently on macOS.

## 6. Data Management

Experiment data must be stored outside the source-code directories.

The system must distinguish:

- Source code.
- Configuration definitions.
- Experiment metadata.
- Raw simulation outputs.
- Process logs.
- Derived analysis results.
- Reports.
- Artifact manifests.

Do not store generated experiment data in `.venv`, `site-packages` or arbitrary source folders.

Do not commit virtual environments or generated output collections.

## 7. Development Rules

1. Read this document before starting any task.
2. Inspect the current repository before changing it.
3. Preserve existing working functionality.
4. Do not create unrelated package files, test fixtures or schemas.
5. Do not copy third-party test data into project-owned directories.
6. Never invent project fields, metrics, units or parameter values.
7. Do not create speculative abstractions.
8. Do not add dependencies without a concrete requirement.
9. Keep modules cohesive and responsibilities explicit.
10. Do not report unexecuted tests as passed.
11. Never interpret process launch as successful simulation completion.
12. Preserve raw data and execution evidence.
13. Do not modify the simulation repository.
14. Do not modify Docker configuration unless explicitly assigned.

## 8. Required Verification

The application must be tested for:

- Experiment definition validation.
- Configuration validation.
- Run lifecycle transitions.
- Process launch and termination.
- Non-zero exit-code handling.
- Interrupted execution handling.
- Missing and malformed output handling.
- Measurement ingestion.
- Schema validation.
- Artifact integrity.
- Statistical calculation correctness.
- Report consistency.
- Reproducibility metadata completeness.

Use test fixtures that represent actual project contracts.

Do not use unrelated third-party schemas as substitutes for project-specific tests.

## 9. Out of Scope

Unless explicitly approved, do not:

- Implement a simulation engine.
- Implement CACC, ACC or vehicle controllers.
- Implement V2V messaging.
- Implement SUMO or OMNeT++ modules.
- Build a generic workflow orchestration platform.
- Add cloud execution or distributed workers.
- Introduce a web dashboard as a prerequisite.
- Add a REST API without a documented consumer requirement.
- Manage Docker images or container infrastructure.
- Create arbitrary database tables or schemas unrelated to experiment lifecycle needs.

## 10. Definition of Done

A task is complete only when:

1. It addresses an explicit experiment-management requirement.
2. Its domain responsibility is clear.
3. Its inputs and outputs are defined.
4. Validation and failure behavior are tested.
5. Raw data and provenance are preserved where applicable.
6. Tests have actually been executed.
7. Documentation describes real behavior.
8. No simulation implementation has been duplicated.
9. No unrelated dependencies or files have been introduced.

Every agent task must state the objective, affected modules, expected behavior, acceptance criteria and test evidence before implementation.