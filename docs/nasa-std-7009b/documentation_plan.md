# NASA-STD-7009B: Documentation Gap Report and Plan

Prepared in EM-FOUNDATION-002 on 2026-12-20. **This project does not claim NASA certification or
formal compliance with NASA-STD-7009B.** The standard is a methodological reference only
(ARC §1, §21 item 10).

## 1. What exists

| Item | Content | Status |
|---|---|---|
| `docs/nasa-std-7009b/standard_mapping.md` | empty (0 bytes) | Placeholder, left empty on purpose (see §2). |
| `docs/architecture/system_architecture.md` §11 | Lists capability factors (data pedigree, verification, validation, development technical review, development process and product management) and results factors (use assessment, input pedigree, uncertainty characterisation, results robustness, use and analysis technical review, use process and product management) | The factor names are **not verified** against the standard's text. |
| `src/.../assessment/models.py`, `domain/enums.py` `AssessmentTopic` | Evidence and rationale records per topic; deliberately no numeric score | Partially implemented, untested. The topic list is project-defined, not a verified copy of the standard's factors. |
| `src/.../verification/` and `configs/verification/requirements.yaml` | Software requirements NFR-01…NFR-12 (ARC §20), tests, JUnit import, traceability matrix | Implemented. Scope is `software_verification` only. |
| `docs/verification/verification_strategy.md`, `docs/verification/requirements_traceability.md` | empty | Placeholders. |

## 2. Verified standard references

**None.** No copy of NASA-STD-7009B, and no excerpt of it, is in either repository, and none
was consulted in this task. Therefore:

- No statement in this repository may cite a clause or requirement number of the standard,
  or claim to satisfy one, until the text has been checked against an official copy. The
  citation must name the revision and date.
- `standard_mapping.md` stays empty until that check is done. It must then hold, for each
  entry: the clause identifier, a short paraphrase, the official source (document, revision,
  date), the project artefact that addresses it, the coverage (full, partial or none) and who
  checked it.
- The factor names in ARC §11 must be compared with the standard and corrected if they differ.
  Until then they are project terminology.

**Needed from the project owner:** an official copy (or the accessible official source) of
NASA-STD-7009B, with its revision and date.

## 3. Missing project documentation (project-specific procedures)

Each of these documents describes *how this project works*. None of them depends on clause
numbers. Each must describe real behaviour, or be marked as a planned procedure.

| # | Document (proposed location) | Purpose | Depends on |
|---|---|---|---|
| D1 | `docs/experiment-management/experiment_design.md` | How an experiment is specified: objective, intended use, independent and controlled variables, repetitions and seeds, acceptance criteria and their source | Domain decision (`domain_model_proposal.md`) |
| D2 | `docs/experiment-management/experiment_lifecycle.md` (placeholder exists) | Execution procedure: preparation, provenance checks, run states, failure handling, retries | Can be written now from `runner_architecture.md` |
| D3 | `docs/verification/verification_strategy.md` (placeholder exists) | Separates **software verification** of the manager (exists) from **model verification** and **model validation** of the simulation (none exist), and says who does each and in which repository | Can be written now for software verification; model V&V needs the simulation owner |
| D4 | `docs/verification/requirements_traceability.md` (placeholder exists) | How requirements are linked to tests, runs and results; how the matrix is produced (`v2v-em verification matrix`) | Can be written now |
| D5 | `docs/verification/validation_plan.md` | Referent data (measurements, literature, analytical cases) against which simulation outputs would be compared, and the comparison method | Measurement contract; source of the referent data |
| D6 | `docs/experiment-management/analysis_procedure.md` | Metric definitions, their inputs, statistical methods, the treatment of failed and excluded runs, and comparability rules | Measurement contract; metric definitions (blocked) |
| D7 | `docs/experiment-management/reporting_procedure.md` | Report contents (PROJECT_SCOPE §2.7), and the separation of measured results, calculated results and interpretation | D6 |
| D8 | `docs/logging/evidence_management.md` | Evidence retention: raw and derived data, hashes, archives, backups, restore and integrity checks | Can be written now from `artifact_structure.md` and `archive/` |
| D9 | `docs/nasa-std-7009b/credibility_assessment_procedure.md` | How assessment records are written and reviewed per topic, without numeric scores or automatic levels (ARC §11) | Verified standard text (§2); D3, D5 |
| D10 | `docs/nasa-std-7009b/uncertainty_and_sensitivity_plan.md` | Which uncertainty sources are recorded, and how (aleatory and epistemic, ARC §11.3). Planned methods only; no algorithms | Verified standard text; D6 |

## 4. Proposed order

1. D2, D3 (software part), D4 and D8. These can be written now from existing, tested behaviour.
2. Obtain and record the official standard reference (§2), then fill `standard_mapping.md`.
3. D1, after the domain decision.
4. D5, D6 and D7, after the measurement contract exists.
5. D9 and D10, last.

Implementation of credibility, uncertainty or sensitivity algorithms is out of scope until
D9 and D10 are approved.
