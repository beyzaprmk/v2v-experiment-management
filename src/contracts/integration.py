"""Manager-side validation and request construction for MSC-IC-001 v1.0.0.

Implements:
- Universal scenario-independent Execution Request construction and JSON Schema validation
- Simulation Manifest ingestion and all 11 validation rules (§5.6)
- Telemetry JSONL event validation (§4.2) and group-based CSV header validation (§4.4)
- Unified ``validate_run_evidence()`` invoked by ``RunCoordinator._finalize()``
"""

import csv
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator

from artifacts.hashing import sha256_file
from artifacts.index import classify_artifact_format
from errors import ContractError
from storage import layout

INTEGRATION_CONTRACT_ID = "MSC-IC-001"
INTEGRATION_CONTRACT_VERSION = "1.0.0"
INTEGRATION_CONTRACT_MAJOR = 1

INTEGRATION_SCHEMAS: tuple[str, ...] = (
    "execution_request",
    "telemetry_event",
    "simulation_manifest",
    "vehicle_telemetry_csv",
)

TELEMETRY_BASE_COLUMNS: tuple[str, ...] = ("run_id", "simulation_time", "vehicle_id")

TELEMETRY_GROUPS: dict[str, tuple[str, ...]] = {
    "vehicle_state": ("x", "y", "speed", "acceleration", "lane", "actual_gap"),
    "cacc_control": ("desired_gap", "actual_gap", "speed_error", "controller_output", "control_mode"),
    "actuator": ("commanded_acceleration", "actual_acceleration"),
    "safety": ("ttc", "actual_gap"),
}

# Full column set (union of base + all initial groups) for backward compatibility.
TELEMETRY_CSV_COLUMNS: tuple[str, ...] = (
    "run_id",
    "simulation_time",
    "vehicle_id",
    "x",
    "y",
    "speed",
    "acceleration",
    "lane",
    "actual_gap",
    "desired_gap",
    "speed_error",
    "controller_output",
    "commanded_acceleration",
    "actual_acceleration",
    "ttc",
    "control_mode",
)


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    severity: str  # "error" | "warning"
    message: str
    artifact_path: str | None = None


@dataclass
class SimulationManifestValidationReport:
    manifest_present: bool
    is_legacy: bool = False
    contract_version: str | None = None
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.manifest_present and not any(i.severity == "error" for i in self.issues)


@cache
def load_integration_schema(name: str) -> Mapping[str, Any]:
    if name not in INTEGRATION_SCHEMAS:
        raise ContractError(f"unknown integration contract {name!r}; known: {', '.join(INTEGRATION_SCHEMAS)}")
    path = resources.files("contracts") / "schemas" / f"integration_v{INTEGRATION_CONTRACT_MAJOR}" / f"{name}.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return schema


@cache
def _integration_validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(dict(load_integration_schema(name)))


def check_contract_version(version: Any) -> tuple[bool, str | None]:
    """Validate semantic version format and major-version compatibility (rejects unknown major)."""
    if not isinstance(version, str):
        return False, f"contract_version must be a string, got {type(version).__name__}"
    parts = version.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return False, f"malformed contract_version {version!r} (expected MAJOR.MINOR.PATCH)"
    major = int(parts[0])
    if major != INTEGRATION_CONTRACT_MAJOR:
        return False, (
            f"unsupported integration contract major version {version!r}; "
            f"Manager supports major version {INTEGRATION_CONTRACT_MAJOR}.x.x"
        )
    return True, None


def validate_integration_document(name: str, document: Mapping[str, Any]) -> list[str]:
    """Validate ``document`` against MSC-IC-001 schema ``name`` and major-version compatibility."""
    errors: list[str] = []
    if "contract_version" in document:
        ok, msg = check_contract_version(document["contract_version"])
        if not ok and msg:
            errors.append(f"contract_version: {msg}")
    schema_errors = sorted(_integration_validator(name).iter_errors(dict(document)), key=lambda e: list(e.absolute_path))
    for err in schema_errors:
        loc = "/".join(map(str, err.absolute_path)) or "<root>"
        errors.append(f"{loc}: {err.message}")
    return errors


def build_execution_request(
    *,
    run_id: str,
    scenario_id: str,
    seed: int,
    execution_mode: str,
    ini_file: str,
    config_name: str,
    parameters: Mapping[str, Any],
    output_dir: str,
    required_artifact_types: Sequence[str] = (),
    required_telemetry_groups: Sequence[str] = (),
    optional_telemetry_groups: Sequence[str] = (),
) -> dict[str, Any]:
    """Build and JSON-Schema-validate a universal MSC-IC-001 execution request."""
    mode = "headless" if execution_mode == "none" else execution_mode
    request: dict[str, Any] = {
        "contract_id": INTEGRATION_CONTRACT_ID,
        "contract_version": INTEGRATION_CONTRACT_VERSION,
        "run_id": run_id,
        "scenario_id": scenario_id,
        "seed": seed,
        "execution_mode": mode,
        "simulation": {
            "ini_file": ini_file,
            "config_name": config_name,
            "parameters": dict(parameters),
        },
        "output_dir": output_dir,
        "evidence": {
            "required_artifact_types": list(dict.fromkeys(required_artifact_types)),
            "required_telemetry_groups": list(dict.fromkeys(required_telemetry_groups)),
            "optional_telemetry_groups": list(dict.fromkeys(optional_telemetry_groups)),
        },
    }
    errors = validate_integration_document("execution_request", request)
    if errors:
        raise ContractError(f"execution request violates {INTEGRATION_CONTRACT_ID}: {'; '.join(errors)}")
    return request


def _resolve_contained_path(run_dir: Path, raw_rel: str) -> Path | None:
    """Resolve ``raw_rel`` inside ``run_dir`` (or ``run_dir/simulation``); reject traversal outside ``run_dir``."""
    posix = PurePosixPath(raw_rel)
    if posix.is_absolute() or ".." in posix.parts:
        return None
    root_resolved = run_dir.resolve()
    for base in (root_resolved, (root_resolved / layout.SIMULATION_DIR).resolve()):
        candidate = (base / raw_rel).resolve()
        try:
            candidate.relative_to(root_resolved)
        except ValueError:
            continue
        if candidate.is_file():
            return candidate
    candidate = (root_resolved / raw_rel).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        return None
    return candidate


def _discovered_artifact_formats(run_dir: Path) -> set[str]:
    """Scan actual files in ``run_dir`` to determine present artifact formats (used for legacy manifests)."""
    formats: set[str] = set()
    if not run_dir.is_dir():
        return formats
    for path in run_dir.rglob("*"):
        if path.is_file() and not path.is_symlink():
            rel = PurePosixPath(path.relative_to(run_dir).as_posix())
            formats.add(classify_artifact_format(rel))
    return formats


def validate_simulation_manifest(
    run_dir: Path,
    *,
    expected_run_id: str,
    expected_scenario_id: str,
    required_artifact_types: Sequence[str] = (),
) -> SimulationManifestValidationReport:
    """Validate ``<run_dir>/simulation/run_manifest.json`` against all 11 rules of MSC-IC-001 §5.6."""
    manifest_path = run_dir / layout.SIMULATION_DIR / layout.MANIFEST_FILE
    # 1. Manifest existence.
    if not manifest_path.is_file():
        issues = [
            ValidationIssue(
                code="manifest_missing",
                severity="error",
                message=f"simulation manifest not found at {manifest_path}",
            )
        ]
        discovered = _discovered_artifact_formats(run_dir)
        for req_type in required_artifact_types:
            if req_type not in discovered:
                issues.append(
                    ValidationIssue(
                        code="required_artifact_missing",
                        severity="error",
                        message=f"required artifact_type {req_type!r} not found in run directory",
                    )
                )
        return SimulationManifestValidationReport(manifest_present=False, issues=issues)

    # 2. JSON syntax.
    try:
        document = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return SimulationManifestValidationReport(
            manifest_present=True,
            issues=[
                ValidationIssue(
                    code="manifest_invalid_json",
                    severity="error",
                    message=f"could not parse simulation/run_manifest.json: {exc}",
                )
            ],
        )
    if not isinstance(document, dict):
        return SimulationManifestValidationReport(
            manifest_present=True,
            issues=[
                ValidationIssue(
                    code="manifest_invalid_type",
                    severity="error",
                    message="simulation/run_manifest.json top level must be a JSON object",
                )
            ],
        )

    # Distinguish legacy pre-MSC-IC-001 manifests (no contract_version) without bypassing required artifact checks.
    if "contract_version" not in document:
        issues = [
            ValidationIssue(
                code="legacy_manifest",
                severity="warning",
                message="simulation/run_manifest.json has no contract_version (pre-MSC-IC-001 legacy format)",
            )
        ]
        if document.get("scenario_id") and document.get("scenario_id") != expected_scenario_id:
            issues.append(
                ValidationIssue(
                    code="scenario_id_mismatch",
                    severity="error",
                    message=(
                        f"legacy simulation manifest scenario_id {document.get('scenario_id')!r} "
                        f"differs from expected {expected_scenario_id!r}"
                    ),
                )
            )
        discovered = _discovered_artifact_formats(run_dir)
        for req_type in required_artifact_types:
            if req_type not in discovered:
                issues.append(
                    ValidationIssue(
                        code="required_artifact_missing",
                        severity="error",
                        message=f"required artifact_type {req_type!r} not found in legacy run outputs",
                    )
                )
        return SimulationManifestValidationReport(manifest_present=True, is_legacy=True, issues=issues)

    report = SimulationManifestValidationReport(
        manifest_present=True,
        contract_version=str(document.get("contract_version")),
    )

    # 3. Contract version & schema compatibility.
    for err in validate_integration_document("simulation_manifest", document):
        code = "unsupported_contract_version" if err.startswith("contract_version:") else "manifest_schema_error"
        report.issues.append(ValidationIssue(code=code, severity="error", message=err))

    # 4. run_id equality.
    if document.get("run_id") != expected_run_id:
        report.issues.append(
            ValidationIssue(
                code="run_id_mismatch",
                severity="error",
                message=(
                    f"simulation manifest run_id {document.get('run_id')!r} "
                    f"differs from active Manager run_id {expected_run_id!r}"
                ),
            )
        )

    # 5. scenario_id equality.
    if document.get("scenario_id") != expected_scenario_id:
        report.issues.append(
            ValidationIssue(
                code="scenario_id_mismatch",
                severity="error",
                message=(
                    f"simulation manifest scenario_id {document.get('scenario_id')!r} "
                    f"differs from requested scenario_id {expected_scenario_id!r}"
                ),
            )
        )

    # 6-10. Artifact containment, existence, size, SHA-256, and status.
    artifacts = document.get("artifacts") if isinstance(document.get("artifacts"), list) else []
    present_types: set[str] = set()
    for entry in artifacts:
        if not isinstance(entry, dict):
            continue
        rel_path = str(entry.get("path", ""))
        art_type = str(entry.get("artifact_type", ""))
        status = entry.get("status")

        resolved = _resolve_contained_path(run_dir, rel_path)
        if resolved is None:
            report.issues.append(
                ValidationIssue(
                    code="artifact_path_escape",
                    severity="error",
                    message=f"artifact path {rel_path!r} escapes assigned run directory",
                    artifact_path=rel_path,
                )
            )
            continue

        if status != "complete":
            report.issues.append(
                ValidationIssue(
                    code="artifact_incomplete_or_failed",
                    severity="error",
                    message=f"artifact {rel_path!r} reported status={status!r}",
                    artifact_path=rel_path,
                )
            )

        if not resolved.is_file():
            report.issues.append(
                ValidationIssue(
                    code="artifact_missing",
                    severity="error",
                    message=f"manifest lists missing artifact {rel_path!r}",
                    artifact_path=rel_path,
                )
            )
            continue

        actual_size = resolved.stat().st_size
        expected_size = entry.get("size_bytes")
        if isinstance(expected_size, int) and actual_size != expected_size:
            report.issues.append(
                ValidationIssue(
                    code="artifact_size_mismatch",
                    severity="error",
                    message=f"artifact {rel_path!r} size mismatch: expected {expected_size}, actual {actual_size}",
                    artifact_path=rel_path,
                )
            )

        expected_hash = entry.get("sha256")
        actual_hash = sha256_file(resolved)
        if isinstance(expected_hash, str) and actual_hash != expected_hash:
            report.issues.append(
                ValidationIssue(
                    code="artifact_hash_mismatch",
                    severity="error",
                    message=f"artifact {rel_path!r} SHA-256 mismatch: expected {expected_hash}, actual {actual_hash}",
                    artifact_path=rel_path,
                )
            )

        if status == "complete" and art_type:
            present_types.add(art_type)

    # 11. Required artifact availability.
    for req_type in required_artifact_types:
        if req_type not in present_types:
            report.issues.append(
                ValidationIssue(
                    code="required_artifact_missing",
                    severity="error",
                    message=f"required artifact_type {req_type!r} not present with status='complete'",
                )
            )

    return report


def validate_telemetry_jsonl(
    path: Path,
    *,
    expected_run_id: str,
    expected_scenario_id: str,
) -> list[ValidationIssue]:
    """Validate every JSONL event line in ``path`` against MSC-IC-001 §4.2."""
    issues: list[ValidationIssue] = []
    if not path.is_file():
        return [ValidationIssue(code="telemetry_missing", severity="error", message=f"JSONL file not found: {path}")]
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except ValueError as exc:
            issues.append(ValidationIssue(code="jsonl_parse_error", severity="error", message=f"{path.name}:{line_no}: {exc}"))
            continue
        if not isinstance(obj, dict):
            issues.append(ValidationIssue(code="jsonl_invalid_type", severity="error", message=f"{path.name}:{line_no}: not an object"))
            continue
        for err in validate_integration_document("telemetry_event", obj):
            issues.append(ValidationIssue(code="telemetry_schema_error", severity="error", message=f"{path.name}:{line_no}: {err}"))
        if obj.get("run_id") != expected_run_id:
            issues.append(
                ValidationIssue(
                    code="run_id_mismatch",
                    severity="error",
                    message=f"{path.name}:{line_no}: run_id {obj.get('run_id')!r} != {expected_run_id!r}",
                )
            )
        if obj.get("scenario_id") != expected_scenario_id:
            issues.append(
                ValidationIssue(
                    code="scenario_id_mismatch",
                    severity="error",
                    message=f"{path.name}:{line_no}: scenario_id {obj.get('scenario_id')!r} != {expected_scenario_id!r}",
                )
            )
    return issues


def validate_telemetry_csv_header(
    path: Path,
    *,
    required_groups: Sequence[str] | None = None,
    optional_groups: Sequence[str] = (),
) -> list[ValidationIssue]:
    """Validate CSV telemetry columns against base columns and declared telemetry groups.

    When ``required_groups`` is ``None``, validates against the full default column set
    (backward compatibility). When a sequence is passed, validates base columns + required
    groups (errors) and optional groups (warnings only).
    """
    if not path.is_file():
        return [ValidationIssue(code="csv_missing", severity="error", message=f"CSV file not found: {path}")]
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
    if header is None:
        return [ValidationIssue(code="csv_empty", severity="error", message=f"CSV file is empty: {path}")]

    header_set = set(header)
    issues: list[ValidationIssue] = []

    if required_groups is None:
        missing = [col for col in TELEMETRY_CSV_COLUMNS if col not in header_set]
        if missing:
            issues.append(
                ValidationIssue(
                    code="csv_missing_columns",
                    severity="error",
                    message=f"{path.name} missing required MSC-IC-001 telemetry columns: {missing}",
                    artifact_path=path.name,
                )
            )
        return issues

    missing_base = [col for col in TELEMETRY_BASE_COLUMNS if col not in header_set]
    if missing_base:
        issues.append(
            ValidationIssue(
                code="csv_missing_base_columns",
                severity="error",
                message=f"{path.name} missing required base telemetry columns: {missing_base}",
                artifact_path=path.name,
            )
        )
    for group in required_groups:
        cols = TELEMETRY_GROUPS.get(group)
        if cols is None:
            continue
        missing = [col for col in cols if col not in header_set]
        if missing:
            issues.append(
                ValidationIssue(
                    code="required_telemetry_group_missing",
                    severity="error",
                    message=f"{path.name} missing required telemetry group {group!r} columns: {missing}",
                    artifact_path=path.name,
                )
            )
    for group in optional_groups:
        cols = TELEMETRY_GROUPS.get(group)
        if cols is None:
            continue
        missing = [col for col in cols if col not in header_set]
        if missing:
            issues.append(
                ValidationIssue(
                    code="optional_telemetry_group_missing",
                    severity="warning",
                    message=f"{path.name} missing optional telemetry group {group!r} columns: {missing}",
                    artifact_path=path.name,
                )
            )
    return issues


def validate_run_evidence(
    run_dir: Path,
    *,
    expected_run_id: str,
    expected_scenario_id: str,
    required_artifact_types: Sequence[str] = (),
    required_telemetry_groups: Sequence[str] = (),
    optional_telemetry_groups: Sequence[str] = (),
) -> SimulationManifestValidationReport:
    """Unified finalization validator: manifest + JSONL events + CSV telemetry groups."""
    report = validate_simulation_manifest(
        run_dir,
        expected_run_id=expected_run_id,
        expected_scenario_id=expected_scenario_id,
        required_artifact_types=required_artifact_types,
    )

    # Scan simulation/ and telemetry/ for JSONL and CSV telemetry artifacts.
    search_dirs = [d for d in (run_dir / layout.SIMULATION_DIR, run_dir / "telemetry") if d.is_dir()]
    jsonl_files: list[Path] = []
    csv_files: list[Path] = []
    for base in search_dirs:
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            if path.suffix.lower() == ".jsonl":
                jsonl_files.append(path)
            elif path.suffix.lower() == ".csv":
                csv_files.append(path)

    for jf in jsonl_files:
        report.issues.extend(
            validate_telemetry_jsonl(jf, expected_run_id=expected_run_id, expected_scenario_id=expected_scenario_id)
        )

    if csv_files:
        for cf in csv_files:
            report.issues.extend(
                validate_telemetry_csv_header(
                    cf,
                    required_groups=required_telemetry_groups,
                    optional_groups=optional_telemetry_groups,
                )
            )
    else:
        for group in required_telemetry_groups:
            report.issues.append(
                ValidationIssue(
                    code="required_telemetry_group_missing",
                    severity="error",
                    message=f"required telemetry group {group!r} missing (no CSV telemetry artifact produced)",
                )
            )
        for group in optional_telemetry_groups:
            report.issues.append(
                ValidationIssue(
                    code="optional_telemetry_group_missing",
                    severity="warning",
                    message=f"optional telemetry group {group!r} not present (no CSV telemetry artifact produced)",
                )
            )

    return report
