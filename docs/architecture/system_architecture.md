# Architecture Document (ARC)
## V2V Experiment Management System

**Project:** V2V Platooning Simulation and Experiment Management  
**Repository:** `v2v-experiment-management`  
**Architecture Type:** Modular, Layered, Component-Based Architecture  
**Primary Language:** Python 3.12  
**Simulation Integration:** Independent Git repository at a configured path (`simulation.repository_path`)  
**Database:** SQLite  
**Logging Format:** JSONL  
**Configuration Format:** YAML / JSON  
**Reference Standard:** NASA-STD-7009B (Model and Simulation Standard)

> **Status of this document.** This is the *target* architecture. The module and file names in
> sections 3 to 13 describe intended responsibilities, not the current source tree: many of the
> listed files do not exist. What is implemented, partially implemented, planned, blocked or
> verified is recorded in `docs/architecture/implementation_status.md`, which takes precedence
> over this document for statements about the current state. Scope and engineering rules are
> defined in `docs/PROJECT_SCOPE.md`.

---

# 1. Purpose and Scope

This document defines the software architecture of the V2V Experiment Management System.

The system is designed to provide a centralized, reproducible, traceable, and auditable environment for managing simulation experiments performed by the V2V Platooning Simulation project.

The Experiment Management System is responsible for:

- Defining and managing simulation scenarios.
- Validating experiment configurations.
- Executing simulations through different execution backends.
- Managing simulation environments and software versions.
- Collecting simulation outputs and measurements.
- Recording structured logs and experiment events.
- Persisting experiment metadata and results.
- Calculating performance and safety metrics.
- Performing requirement-based verification.
- Supporting model and simulation credibility assessments.
- Characterizing uncertainty, sensitivity, and robustness.
- Generating experiment reports.
- Archiving experiment artifacts and verifying their integrity.

The system is designed to support the methodological principles of NASA-STD-7009B.

It does not claim NASA certification or compliance. The standard is used as a methodological reference for structuring model and simulation credibility activities.

## 1.1 Architectural Objectives

The architecture shall satisfy the following objectives:

| ID | Objective |
|---|---|
| ARC-OBJ-01 | Separate simulation implementation from experiment management. |
| ARC-OBJ-02 | Support both Docker-based and native Linux execution. |
| ARC-OBJ-03 | Ensure reproducibility through configuration and environment provenance. |
| ARC-OBJ-04 | Preserve raw simulation outputs and experiment logs. |
| ARC-OBJ-05 | Maintain traceability between requirements, tests, runs, and results. |
| ARC-OBJ-06 | Support independent metric calculation and statistical analysis. |
| ARC-OBJ-07 | Support NASA-STD-7009B-informed credibility assessment. |
| ARC-OBJ-08 | Ensure artifact integrity through cryptographic checksums. |
| ARC-OBJ-09 | Support incremental development and independent module testing. |
| ARC-OBJ-10 | Avoid unnecessary dependencies between architectural components. |

---

# 2. System Context

The project consists of two independent Git repositories.

## 2.1 Simulation Repository

Repository:

`v2v-platooning-simulation`

This repository contains the actual simulation environment and simulation implementation.

Its responsibilities include:

- SUMO traffic and vehicle mobility simulation.
- OMNeT++ network simulation.
- Veins communication between SUMO and OMNeT++.
- Plexe platooning and CACC functionality.
- Custom C++ implementations.
- V2V messaging mechanisms.
- Platoon maneuver coordination.
- Emergency braking and safety mechanisms.
- Simulation scenario definitions and configurations.

The simulation repository must remain executable independently of the Experiment Management System.

It must not depend on the Python experiment manager to perform its core simulation functions.

## 2.2 Experiment Management Repository

Repository:

`v2v-experiment-management`

This repository contains the experiment orchestration, data management, analysis, verification, assessment, and reporting infrastructure.

The two repositories are independently maintained Git repositories. A Git submodule is not
required. The location of the simulation repository is configured
(`simulation.repository_path` in the manager configuration) and must not be hard-coded.

The exact simulation source version of every run is identified by the simulation repository's
commit SHA and working-tree state, which are recorded in the run manifest (section 16).

This provides a reproducible relationship between experiment definitions and simulation source versions.

## 2.3 System Context Diagram

```mermaid
flowchart TB
    USER[Researcher / Experiment Operator]

    subgraph EMS["V2V Experiment Management"]
        CLI[CLI]
        CONFIG[Configuration]
        SCENARIO[Scenario Management]
        RUNNER[Simulation Runner]
        MANIFEST[Manifest and Provenance]
        COLLECTOR[Data Collection]
        LOGGING[Structured Logging]
        DATABASE[(SQLite Database)]
        METRICS[Metric Calculation]
        VERIFICATION[Verification]
        ASSESSMENT[Credibility Assessment]
        REPORTING[Reporting]
        ARCHIVE[Archive and Backup]
    end

    subgraph SIM["V2V Platooning Simulation - independent repository"]
        SUMO[SUMO]
        OMNET[OMNeT++]
        VEINS[Veins]
        PLEXE[Plexe]
        CUSTOM[Custom C++ Modules]
    end

    USER --> CLI
    CLI --> CONFIG
    CLI --> SCENARIO
    SCENARIO --> RUNNER
    CONFIG --> RUNNER
    RUNNER --> MANIFEST
    RUNNER --> SIM

    SUMO <--> VEINS
    OMNET <--> VEINS
    PLEXE --> CUSTOM

    SIM --> COLLECTOR
    COLLECTOR --> LOGGING
    COLLECTOR --> METRICS

    MANIFEST --> DATABASE
    LOGGING --> DATABASE
    METRICS --> DATABASE
    VERIFICATION --> DATABASE
    ASSESSMENT --> DATABASE

    DATABASE --> REPORTING
    REPORTING --> ARCHIVE
    ARCHIVE --> DATABASE
```

---

# 3. Architectural Style

The system adopts a modular layered architecture with explicit component boundaries.

The architecture is divided into the following logical layers:

1. Interface Layer
2. Configuration and Scenario Layer
3. Execution Layer
4. Data Acquisition and Logging Layer
5. Persistence Layer
6. Analysis and Verification Layer
7. Assessment Layer
8. Reporting and Archiving Layer

Each layer has a defined responsibility.

A component must not bypass its designated interfaces to directly manipulate another component's internal implementation.

## 3.1 Interface Layer

Location:

`src/v2v_experiment_manager/cli/`

The CLI provides the primary user interface.

It exposes experiment management operations without requiring users to interact directly with internal Python modules.

Responsibilities:

- Environment inspection.
- Scenario listing and validation.
- Experiment execution.
- Run inspection.
- Metric calculation.
- Verification execution.
- Report generation.
- Archive and backup operations.

CLI commands must delegate business logic to the corresponding application modules.

The CLI must not contain simulation execution logic, database queries, metric formulas, or assessment algorithms.

## 3.2 Configuration Layer

Location:

`src/v2v_experiment_manager/config/`

The configuration layer loads and validates system-level configuration.

Responsibilities:

- Loading YAML configuration files.
- Validating configuration structures.
- Resolving environment-specific paths.
- Managing database and logging settings.
- Loading Docker and native execution settings.
- Providing typed configuration objects.

Environment-specific configuration must remain separate.

A path valid inside a Docker container must not be assumed to be valid on a native Linux host.

Configuration values must not be duplicated across unrelated modules.

## 3.3 Scenario Management Layer

Location:

`src/v2v_experiment_manager/scenario/`

This module manages the definition and validation of simulation scenarios.

Responsibilities:

- Scenario loading.
- Scenario metadata management.
- Scenario parameter validation.
- Scenario registration.
- Scenario configuration generation.
- Scenario version identification.

A scenario definition must be independent of the execution backend.

The same scenario should be executable through Docker or native Linux, provided the required simulation environment is available.

Scenario definitions must explicitly identify relevant experiment parameters, including:

- Platoon size.
- Random seed.
- Communication conditions.
- Packet loss configuration.
- Simulation duration.
- Simulation synchronization step.
- Maneuver type.
- Vehicle configuration.
- Traffic configuration.

The scenario generator must not silently modify registered scenario definitions.

Generated configurations must be identifiable and associated with their source scenario.

---

# 4. Simulation Execution Architecture

Location:

`src/v2v_experiment_manager/runner/`

The runner subsystem is responsible for executing simulations through interchangeable backends.

The execution architecture must isolate process management from experiment logic.

## 4.1 SimulationRunner Protocol

File:

`runner/protocol.py`

Defines the common interface for all execution backends.

The interface must provide a consistent execution contract.

Conceptually:

```python
class SimulationRunner(Protocol):
    def execute(self, spec: RunSpec) -> RunResult:
        ...
```

All execution backends must implement this interface.

The experiment management system must depend on the protocol rather than directly depending on a specific runner implementation.

## 4.2 Runner Models

File:

`runner/models.py`

Defines shared execution data structures.

Primary models:

- `RunSpec`
- `RunResult`
- `ExecutionBackend`
- `ExecutionStatus`

`RunSpec` represents an immutable execution request.

It should contain:

- Run ID.
- Scenario ID.
- Random seed.
- Simulation repository path.
- Output directory.
- Execution arguments.
- Allowlisted environment variables.
- Timeout configuration.
- Relevant simulation parameters.

Mutable collections inside `RunSpec` must not be exposed for uncontrolled modification.

`RunResult` represents the outcome of an execution.

It should contain:

- Run ID.
- Backend identifier.
- Return code.
- Execution duration.
- Timeout status.
- Output paths.
- Standard output path.
- Standard error path.

## 4.3 LocalSubprocessRunner

File:

`runner/local.py`

Executes simulations using native Linux processes.

Responsibilities:

- Starting simulation processes.
- Managing subprocess lifecycles.
- Capturing standard output and standard error.
- Handling process timeouts.
- Terminating process groups when necessary.
- Returning normalized execution results.

This backend supports team members who use native Linux installations.

## 4.4 DockerExecRunner

File:

`runner/docker.py`

Executes simulations inside Docker environments.

Responsibilities:

- Interacting with the configured Docker environment.
- Checking container availability.
- Executing simulation commands.
- Capturing execution output.
- Handling timeout and process termination.
- Returning normalized execution results.

The Docker backend must not assume that a running container can receive new volume mounts through `docker exec`.

Required host-container mounts must be configured when the container is created.

The backend must verify that required paths are accessible inside the selected container.

## 4.5 Runner Factory

File:

`runner/factory.py`

Selects the appropriate execution backend based on configuration.

The factory must isolate backend selection from other modules.

The experiment management system must not contain repeated Docker-versus-native conditional logic throughout the application.

## 4.6 Process Management

File:

`runner/process.py`

Provides reusable process lifecycle management.

Responsibilities:

- Process creation.
- Output streaming.
- Timeout monitoring.
- Exit code handling.
- Process termination.
- Execution duration measurement.

Standard output and standard error must be streamed to persistent files rather than retained entirely in memory.

## 4.7 Environment Inspection

File:

`runner/environment.py`

Inspects and records execution environment information.

Relevant information includes:

- Operating system.
- CPU architecture.
- Python version.
- Docker version, when applicable.
- SUMO version.
- OMNeT++ version.
- Veins version.
- Plexe version.
- Simulation repository commit.

The environment checker must distinguish between detected versions and expected versions.

A version mismatch must be recorded and reported explicitly.

---

# 5. Manifest and Provenance Architecture

Location:

`src/v2v_experiment_manager/manifest/`

The manifest subsystem provides a permanent record of each simulation execution.

Every execution must have a corresponding `run_manifest.json`.

## 5.1 Manifest Models

File:

`manifest/models.py`

Defines the manifest data structures.

The manifest must include:

### Identification

- Run ID.
- Experiment ID.
- Scenario ID.
- Random seed.

### Source Provenance

- Simulation repository URL.
- Simulation repository commit SHA.
- Experiment Manager repository commit SHA.
- Configuration file hash.

### Environment Provenance

- Operating system.
- CPU architecture.
- Python version.
- SUMO version.
- OMNeT++ version.
- Veins version.
- Plexe version.
- Docker image digest, when applicable.

### Execution Information

- Backend.
- Command arguments.
- Working directory.
- Allowlisted environment configuration.
- Start timestamp.
- End timestamp.
- Execution duration.
- Return code.
- Timeout status.

### Artifact Information

- Artifact paths.
- Artifact types.
- File sizes.
- SHA-256 checksums.

Sensitive information and unrestricted environment variables must never be written into manifests.

## 5.2 Manifest Writer

File:

`manifest/writer.py`

Creates and updates manifests.

The manifest must be written before execution begins.

After execution, the manifest must be updated with the final execution status and artifact information.

Updates must be atomic to avoid leaving partially written manifests.

## 5.3 Manifest Validator

File:

`manifest/validator.py`

Validates manifests against the corresponding JSON schema.

Invalid manifests must not silently enter the experiment database as valid records.

## 5.4 Hashing

File:

`manifest/hashing.py`

Calculates SHA-256 hashes for:

- Configuration files.
- Simulation source snapshots where applicable.
- Raw logs.
- Measurement files.
- Analysis outputs.
- Generated reports.

Hash calculation must not modify source artifacts.

## 5.5 Provenance

File:

`manifest/provenance.py`

Collects information required to establish the origin of an experiment.

The provenance record must make it possible to identify the exact source code, configuration, execution environment, and random seed associated with a run.

---

# 6. Data Collection Architecture

Location:

`src/v2v_experiment_manager/collector/`

The collector subsystem is responsible for organizing simulation outputs into a consistent structure.

It must not modify the simulation's internal control behavior.

## 6.1 Collector Interface

File:

`collector/base.py`

Defines the common collector interface.

All collectors must follow a consistent lifecycle and output contract.

## 6.2 SUMO Collector

File:

`collector/sumo.py`

Handles vehicle and mobility measurements.

Potential measurements:

- Vehicle position.
- Vehicle speed.
- Acceleration.
- Inter-vehicle distance.
- Simulation time.
- Vehicle ID.

## 6.3 OMNeT++ Collector

File:

`collector/omnetpp.py`

Handles network simulation outputs.

Potential measurements:

- Packet transmission events.
- Packet reception events.
- Packet loss information.
- Packet timestamps.
- Communication delay.
- Network-related statistics.

## 6.4 CACC Collector

File:

`collector/cacc.py`

Handles control-related measurements.

Potential measurements:

- Desired speed.
- Actual speed.
- Desired gap.
- Actual gap.
- Acceleration command.
- Control error.
- Controller mode.

## 6.5 Messaging Collector

File:

`collector/messaging.py`

Handles application-level V2V communication events.

Potential measurements:

- CAM generation and reception.
- DENM generation and reception.
- Message identifiers.
- Sender and receiver IDs.
- Message timestamps.
- Message delivery status.

## 6.6 Safety Collector

File:

`collector/safety.py`

Handles safety-related measurements.

Potential measurements:

- Time-to-Collision.
- Minimum inter-vehicle distance.
- Emergency braking events.
- Safety threshold violations.
- Fallback activation.

## 6.7 FSM Collector

File:

`collector/fsm.py`

Handles maneuver coordination events.

Potential measurements:

- FSM state transitions.
- Join requests.
- Split requests.
- Handover requests.
- Lane-change requests.
- ACK and NACK events.
- Maneuver completion or failure.

## 6.8 Artifact Collector

File:

`collector/artifact.py`

Discovers and registers generated output artifacts.

It must preserve the original files and register their metadata and checksums.

---

# 7. Logging Architecture

Location:

`src/v2v_experiment_manager/logging/`

The logging subsystem provides structured, correlated, and persistent experiment event records.

## 7.1 Logging Format

JSONL is the standard event logging format.

Each line represents one independent event.

The common event structure should contain:

- `event_id`
- `run_id`
- `scenario_id`
- `simulation_time`
- `wall_time`
- `component`
- `event_type`
- `vehicle_id`
- `message_id`
- `severity`
- `payload`

Simulation time and wall-clock time must remain separate.

Simulation time describes the simulated system timeline.

Wall-clock time describes real execution time.

## 7.2 Event Logger

File:

`logging/event_logger.py`

Provides the application-level event logging interface.

## 7.3 JSONL Writer

File:

`logging/jsonl_writer.py`

Writes structured events to JSONL files.

It must support incremental writes and handle high-volume logging without requiring all events to remain in memory.

## 7.4 Structured Logger

File:

`logging/structured_logger.py`

Provides consistent logging configuration across application components.

## 7.5 Log Schema

File:

`logging/log_schema.py`

Validates the common event structure.

## 7.6 Correlation

File:

`logging/correlation.py`

Provides correlation between events belonging to the same run, scenario, vehicle, message, or maneuver.

Where possible, packet identifiers and event identifiers must be preserved across the communication lifecycle.

---

# 8. Database Architecture

Location:

`src/v2v_experiment_manager/database/`

The database subsystem uses SQLite for structured experiment metadata and result records.

The database is not intended to store every high-frequency raw simulation measurement.

High-volume time-series data must be stored in external measurement files, with their metadata and locations registered in SQLite.

## 8.1 Database Models

File:

`database/models.py`

Defines persistent entities.

The logical data model should include:

- Experiments.
- Scenarios.
- Simulation runs.
- Environment snapshots.
- Run configurations.
- Requirements.
- Verification tests.
- Verification results.
- Metric results.
- Assessment records.
- Uncertainty records.
- Issues.
- Log artifacts.
- Artifact checksums.
- Requirement traceability relationships.

## 8.2 Database Connection

File:

`database/connection.py`

Manages SQLite connections, session configuration, and database initialization.

## 8.3 Repository

File:

`database/repository.py`

Provides controlled data access operations.

Business logic must not execute raw database operations throughout unrelated modules.

## 8.4 Unit of Work

File:

`database/unit_of_work.py`

Coordinates database transactions.

Operations that must succeed or fail together should be committed within a single transaction.

## 8.5 Database Migrations

Schema evolution must be managed through Alembic migrations.

Existing experiment records must not be destroyed by schema updates.

Database migrations must be tested against a copy of existing data before deployment.

---

# 9. Metrics and Analysis Architecture

Location:

`src/v2v_experiment_manager/metrics/`

The metrics subsystem calculates quantitative performance and safety indicators.

Metric definitions must be explicit and independently testable.

## 9.1 Network Metrics

File:

`metrics/network.py`

Responsible for network-related indicators, including:

- Packet Delivery Ratio (PDR).
- End-to-end latency.
- Jitter.
- Packet loss ratio.
- Communication reliability.

Each metric must specify its measurement basis, observation window, units, and handling of missing data.

For example, PDR must explicitly define which transmitted and received packets belong to the measurement population.

## 9.2 CACC Metrics

File:

`metrics/cacc.py`

Responsible for:

- Speed tracking error.
- Gap tracking error.
- Acceleration response.
- Speed variance.
- String stability indicators.

String stability calculations must explicitly define the system input, output, topology, and frequency range.

## 9.3 Safety Metrics

File:

`metrics/safety.py`

Responsible for:

- Time-to-Collision.
- Minimum separation distance.
- Emergency braking response.
- Safety threshold violations.

The implementation must document the mathematical definition and assumptions used for each metric.

## 9.4 Platoon Metrics

File:

`metrics/platoon.py`

Responsible for platoon-level performance measurements.

Examples:

- Inter-vehicle spacing consistency.
- Platoon speed consistency.
- Platoon stability.
- Platoon formation and maintenance.

## 9.5 Statistical Metrics

File:

`metrics/statistical.py`

Responsible for statistical analysis.

Potential methods:

- Mean and standard deviation.
- Median and percentiles.
- Confidence intervals.
- Distribution analysis.
- Multi-seed comparison.
- Comparative statistical tests.

The statistical method must match the experiment design and the underlying data assumptions.

## 9.6 Metric Definitions

File:

`metrics/definitions.py`

Acts as the central registry of metric definitions.

Every metric must have:

- Unique metric ID.
- Name.
- Description.
- Unit.
- Formula or calculation method.
- Input data requirements.
- Measurement window.
- Interpretation.
- Applicable acceptance criterion, if defined.

## 9.7 Metric Calculator

File:

`metrics/calculator.py`

Coordinates metric calculation and stores results through the database layer.

Metric calculations must be deterministic for identical inputs and calculation settings.

---

# 10. Verification Architecture

Location:

`src/v2v_experiment_manager/verification/`

The verification subsystem evaluates simulation and experiment outputs against predefined requirements.

It establishes traceability between project requirements, test definitions, execution runs, and verification outcomes.

## 10.1 Requirements

File:

`verification/requirements.py`

Defines and loads project requirements.

Each requirement must have a unique identifier, description, verification method, and acceptance criterion where applicable.

## 10.2 Test Registry

File:

`verification/test_registry.py`

Maintains the registry of verification tests.

## 10.3 Test Executor

File:

`verification/test_executor.py`

Executes registered verification checks against experiment outputs.

## 10.4 Assertions

File:

`verification/assertions.py`

Provides reusable comparison and acceptance functions.

## 10.5 Results

File:

`verification/results.py`

Stores and interprets verification outcomes.

Possible outcomes include:

- PASS
- FAIL
- INCONCLUSIVE
- NOT_EXECUTED
- NOT_APPLICABLE

An inconclusive result must not be reported as a pass.

## 10.6 Traceability

File:

`verification/traceability.py`

Maintains relationships between:

- Project requirements.
- Verification procedures.
- Experiment scenarios.
- Simulation runs.
- Measured metrics.
- Verification results.

A requirement must be traceable to its supporting evidence.

---

# 11. Assessment Architecture

Location:

`src/v2v_experiment_manager/assessment/`

This subsystem supports credibility assessment using NASA-STD-7009B as its methodological reference.

It must distinguish between model and simulation capability assessment and assessment of simulation results.

It must not automatically assign a credibility level solely from whether tests pass.

## 11.1 Capability Assessment

File:

`assessment/capability.py`

Supports evaluation of model and simulation capability factors, including:

- Data pedigree.
- Verification.
- Validation.
- Development technical review.
- Development process and product management.

## 11.2 Results Assessment

File:

`assessment/results.py`

Supports evaluation of results-related factors, including:

- Use assessment.
- Input pedigree.
- Uncertainty characterization.
- Results robustness.
- Use and analysis technical review.
- Use process and product management.

## 11.3 Uncertainty

File:

`assessment/uncertainty.py`

Documents and evaluates uncertainty sources.

The system should distinguish between:

- Aleatory uncertainty.
- Epistemic uncertainty.

Uncertainty records must include their source, characterization method, assumptions, and impact on the results.

## 11.4 Sensitivity

File:

`assessment/sensitivity.py`

Evaluates how variations in model inputs and experiment parameters affect simulation outputs.

## 11.5 Robustness

File:

`assessment/robustness.py`

Evaluates the stability of conclusions under relevant variations in experimental conditions and assumptions.

## 11.6 Credibility

File:

`assessment/credibility.py`

Aggregates assessment evidence and records the rationale for the resulting credibility assessment.

The assessment must retain factor-level evidence and must not conceal weak factors through an unqualified average score.

## 11.7 Criticality

File:

`assessment/criticality.py`

Supports the evaluation of simulation criticality and the level of assessment effort appropriate to the intended use.

---

# 12. Reporting Architecture

Location:

`src/v2v_experiment_manager/reporting/`

The reporting subsystem converts experiment records, measurements, verification outcomes, and assessment evidence into structured reports.

Reports must be generated from persisted experiment data rather than manually reconstructed values.

## 12.1 Run Report

File:

`reporting/run_report.py`

Produces an individual simulation execution report.

## 12.2 Experiment Report

File:

`reporting/experiment_report.py`

Produces an experiment-level summary that may include multiple runs and random seeds.

## 12.3 Statistical Report

File:

`reporting/statistical_report.py`

Produces statistical summaries and confidence interval analyses.

## 12.4 Comparison

File:

`reporting/comparison.py`

Compares different scenarios, configurations, and experiment groups.

## 12.5 Figures

File:

`reporting/figures.py`

Generates reproducible figures from recorded measurement and analysis data.

All generated figures must be traceable to their input data and calculation settings.

---

# 13. Archive and Backup Architecture

Location:

`src/v2v_experiment_manager/archive/`

The archive subsystem preserves experiment evidence and supports integrity verification and restoration.

## 13.1 Archive Manager

File:

`archive/manager.py`

Coordinates archive operations.

## 13.2 Checksums

File:

`archive/checksums.py`

Calculates and verifies artifact checksums.

## 13.3 Backup

File:

`archive/backup.py`

Creates consistent backups of experiment metadata and associated artifacts.

SQLite backups must use a database-safe backup mechanism rather than copying an active database file without accounting for its journal or WAL state.

## 13.4 Restore

File:

`archive/restore.py`

Restores archived experiment data and metadata.

## 13.5 Integrity

File:

`archive/integrity.py`

Verifies the integrity of archived experiment artifacts.

Original raw logs and measurement files must not be silently overwritten during analysis or report generation.

---

# 14. Data Flow and Experiment Lifecycle

The experiment lifecycle is divided into controlled stages.

1. Experiment configuration.
2. Scenario loading.
3. Scenario validation.
4. Environment inspection.
5. Run registration.
6. Manifest initialization.
7. Simulation execution.
8. Output collection.
9. Structured logging.
10. Artifact registration.
11. Metric calculation.
12. Requirement-based verification.
13. Credibility assessment.
14. Reporting.
15. Archiving and integrity verification.

## 14.1 Lifecycle Diagram

```mermaid
flowchart TD
    A[Experiment Configuration] --> B[Scenario Validation]
    B --> C[Environment Validation]
    C --> D[Create Run Record]
    D --> E[Initialize Manifest]
    E --> F[Select Execution Backend]
    F --> G[Execute Simulation]
    G --> H[Collect Outputs]
    H --> I[Persist Logs and Artifacts]
    I --> J[Calculate Metrics]
    J --> K[Run Verification]
    K --> L[Perform Assessment]
    L --> M[Generate Reports]
    M --> N[Archive and Verify Integrity]
```

## 14.2 Execution Failure Handling

Every execution must have a persistent run record.

Supported run states should include:

- CREATED
- VALIDATING
- RUNNING
- COMPLETED
- FAILED
- TIMED_OUT
- INTERRUPTED

A failed or interrupted run must retain:

- Its run identifier.
- Initial manifest.
- Available logs.
- Execution metadata.
- Failure reason.
- Exit code, when available.
- Generated partial artifacts.

A failed run must not be automatically deleted or treated as a successful experiment.

---

# 15. Data Storage Strategy

The system uses different storage formats according to data characteristics.

| Data Type | Storage |
|---|---|
| Experiment metadata | SQLite |
| Scenario definitions | YAML / JSON |
| Run manifest | JSON |
| Structured events | JSONL |
| High-volume time-series | CSV |
| Statistical results | JSON / SQLite |
| Verification results | JSON / SQLite |
| Assessment records | JSON / SQLite |
| Figures | PNG / SVG / PDF |
| Reports | PDF / Markdown |
| Integrity information | SHA-256 manifest |

The database stores metadata and relationships.

Raw measurement files remain separate from the database.

This separation prevents high-frequency simulation data from unnecessarily increasing database write load.

All experiment outputs, databases, logs, measurements, reports, archives, and backups must be stored outside Git repositories. Persistent experiment data must reside on the host filesystem in a separately configurable workspace directory. Docker containers may access this directory through explicitly configured bind mounts, but containers must not be the sole storage location for experiment data.

## 15.1 Data Integrity Rules

- Raw simulation outputs must be preserved.
- Analysis outputs must be stored separately.
- Every run must have a unique identifier.
- Every artifact must be associated with its originating run.
- Artifact hashes must be recorded.
- Database changes must use transactions.
- Failed runs must remain traceable.
- Archived artifacts must be verifiable.

---

# 16. Repository Independence Rules

The simulation repository is a separate Git repository at a configured location.

The following rules apply:

1. The simulation repository location must be configurable; it must not be hard-coded, and no
   particular integration mechanism (such as a Git submodule) is required.
2. The simulation repository must not be treated as an automatically updated dependency.
3. Simulation source changes must be committed in the simulation repository.
4. Experiment Manager changes must be committed in the Experiment Management repository.
5. Every experiment manifest must record the exact simulation commit SHA.
6. A run must not silently execute against uncommitted simulation changes.

Before executing an experiment, the system should inspect the simulation repository's Git state.

If uncommitted changes are detected, execution must either be blocked or explicitly permitted under a documented development mode. In either case, the working-tree state must be recorded; a commit SHA alone is insufficient to identify modified source content.

---

# 17. Dependency and Coupling Rules

The architecture must maintain clear dependency boundaries.

## 17.1 General Rules

- CLI commands depend on application services, not internal implementation details.
- Runner implementations must satisfy the common runner protocol.
- Scenario definitions must not depend on Docker or native execution details.
- Manifest generation must not depend on metric calculation.
- Collectors must not modify simulation control behavior.
- Metric calculation must not directly execute simulation processes.
- Verification must consume defined evidence and metric interfaces.
- Assessment must consume documented evidence rather than directly accessing arbitrary simulation internals.
- Reporting must consume persisted results.
- Archive operations must preserve original evidence.
- Database access must be centralized through the database layer.

## 17.2 Dependency Direction

The preferred dependency direction is:

```text
CLI
 |
 v
Application / Orchestration
 |
 +---- Configuration
 +---- Scenario
 +---- Runner
 +---- Manifest
 +---- Collector
 +---- Logging
 +---- Metrics
 +---- Verification
 +---- Assessment
 +---- Reporting
 +---- Archive
 |
 v
Database / Persistence
```

Shared models and interfaces should be placed at stable boundaries to avoid circular dependencies.

The database layer must not import CLI, reporting, runner, or assessment modules.

No circular imports are permitted.

---

# 18. Configuration and Environment Portability

The Experiment Management System must support heterogeneous team environments.

Supported execution environments:

- Docker-based Ubuntu 24.04 environments.
- Native Linux environments.

Expected simulation toolchain:

| Component | Expected Version |
|---|---|
| Ubuntu | 24.04 |
| SUMO | 1.22.0 |
| OMNeT++ | 6.2.0 |
| Veins | 5.3.1 |
| Plexe | 3.2 |
| Python | 3.12 |

Expected versions must be centrally defined and validated.

The system must not assume that every team member uses the same host operating system or filesystem paths.

Host paths and container paths must be resolved through environment-specific configuration.

The SQLite database and experiment archive should normally remain on the host filesystem.

---

# 19. Testing Strategy

Testing must be performed at multiple levels.

## 19.1 Unit Tests

Each independent module must have unit tests.

Examples:

- Manifest validation.
- Hash calculation.
- Scenario validation.
- Metric calculations.
- Database repositories.
- Verification assertions.
- Assessment calculations.

## 19.2 Integration Tests

Integration tests must verify interactions between modules.

Examples:

- Local runner execution.
- Docker runner execution.
- Runner and manifest integration.
- Simulation and collector integration.
- Collector and artifact registration.
- Database and metric persistence.

## 19.3 End-to-End Tests

End-to-end testing must exercise the experiment lifecycle.

A minimal lifecycle test should:

1. Load a known test scenario.
2. Validate the environment.
3. Create a run record.
4. Execute a minimal simulation.
5. Collect outputs.
6. Write a manifest.
7. Calculate at least one metric.
8. Persist results.
9. Verify artifact checksums.

## 19.4 Regression Tests

Previously validated behavior must be protected by regression tests.

Changes to schemas, metric formulas, runner behavior, or database models must not silently invalidate existing experiment records.

---

# 20. Non-Functional Requirements

| ID | Requirement |
|---|---|
| NFR-01 | The experiment manager must support Docker and native Linux execution. |
| NFR-02 | Simulation execution must be independent of the CLI implementation. |
| NFR-03 | Every run must have a persistent execution record. |
| NFR-04 | Raw logs must be preserved. |
| NFR-05 | High-volume measurements must not require per-sample SQLite writes. |
| NFR-06 | All registered artifacts must support integrity verification. |
| NFR-07 | Experiment configuration and source provenance must be recoverable. |
| NFR-08 | Failed and interrupted executions must remain traceable. |
| NFR-09 | Metric definitions must be explicit and testable. |
| NFR-10 | Database schema changes must be migration-controlled. |
| NFR-11 | The system must support reproducible analysis. |
| NFR-12 | Sensitive information must not be included in experiment logs or manifests. |

---

# 21. Architectural Constraints

The following constraints are mandatory:

1. The simulation repository must remain independently executable.
2. The Experiment Management System must not modify simulation source files during normal execution.
3. The simulation repository location must be configurable; a Git submodule is not required.
4. Docker and native execution must use the same experiment configuration and output contract.
5. The host must own the persistent experiment database and archive by default.
6. Raw measurements must be preserved independently of calculated results.
7. All experiment runs must have unique IDs and manifests.
8. Simulation time and wall-clock time must not be conflated.
9. Verification and credibility assessment must remain distinct.
10. NASA-STD-7009B must be used as a methodological reference without claiming certification.
11. Metric formulas and acceptance thresholds must be documented and version-controlled.
12. No experiment result may be fabricated or inferred from configuration targets.

---

# 22. Implementation Principles

Development must follow the architecture incrementally.

The initial implementation must establish the execution and provenance foundation before adding advanced analysis and assessment capabilities.

Recommended implementation order:

1. Configuration and path resolution.
2. Runner protocol and execution models.
3. Local and Docker runner implementations.
4. Environment inspection.
5. Manifest generation and provenance.
6. Scenario loading and validation.
7. Logging and data collection.
8. Database persistence.
9. Artifact archiving and integrity verification.
10. Metric calculation.
11. Requirement-based verification.
12. NASA-STD-7009B-informed assessment.
13. Reporting and statistical comparison.
14. End-to-end integration.

Each stage must have unit and integration tests appropriate to its functionality.

A module must not be considered implemented merely because its directory or source files exist. Implementation status requires executable functionality and corresponding tests.

---

# 23. Definition of Architectural Completion

The Experiment Management System architecture is considered operational when the following workflow can be completed reproducibly:

- A researcher selects a scenario.
- The system validates its configuration.
- The system identifies the execution environment.
- The system selects the appropriate runner.
- The simulation executes without requiring manual intervention.
- Logs and measurement artifacts are collected.
- A complete execution manifest is generated.
- Results and metadata are registered in SQLite.
- Metrics are calculated from recorded measurements.
- Verification results are associated with project requirements.
- Assessment evidence is recorded.
- Reports are generated from persisted data.
- Artifacts can be archived and their integrity verified.
- The experiment can be traced back to its exact scenario, configuration, source revision, random seed, and execution environment.

The architecture is intended to provide a reproducible and traceable experimental framework for evaluating V2V communication and autonomous platooning behavior.