"""Requirement traceability and JUnit result import.

Roll-up rule per requirement (over the latest result of each linked test):
any FAIL -> fail; else any INCONCLUSIVE -> inconclusive; else any NOT_EXECUTED or missing
result -> not_executed; else all NOT_APPLICABLE -> not_applicable; else pass.
An inconclusive or unexecuted test therefore never yields "pass".
"""

import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from v2v_experiment_manager.artifacts.hashing import sha256_file
from v2v_experiment_manager.domain.enums import VerificationOutcome, VerificationScope
from v2v_experiment_manager.errors import ArtifactIntegrityError
from v2v_experiment_manager.verification.models import EvidenceRef, Requirement, VerificationResult, VerificationTest


class TraceStatus(StrEnum):
    NOT_COVERED = "not_covered"
    NOT_EXECUTED = "not_executed"
    PASS = "pass"
    FAIL = "fail"
    INCONCLUSIVE = "inconclusive"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class TraceRow:
    requirement_id: str
    test_ids: tuple[str, ...]
    scopes: tuple[VerificationScope, ...]
    outcomes: dict[str, VerificationOutcome | None]
    status: TraceStatus


def latest_results(results: Iterable[VerificationResult]) -> dict[str, VerificationResult]:
    latest: dict[str, VerificationResult] = {}
    for result in results:
        current = latest.get(result.test_id)
        if current is None or result.evaluated_at > current.evaluated_at:
            latest[result.test_id] = result
    return latest


def roll_up(outcomes: Sequence[VerificationOutcome | None]) -> TraceStatus:
    if not outcomes:
        return TraceStatus.NOT_COVERED
    if VerificationOutcome.FAIL in outcomes:
        return TraceStatus.FAIL
    if VerificationOutcome.INCONCLUSIVE in outcomes:
        return TraceStatus.INCONCLUSIVE
    if None in outcomes or VerificationOutcome.NOT_EXECUTED in outcomes:
        return TraceStatus.NOT_EXECUTED
    if all(o is VerificationOutcome.NOT_APPLICABLE for o in outcomes):
        return TraceStatus.NOT_APPLICABLE
    return TraceStatus.PASS


def build_matrix(
    requirements: Sequence[Requirement], tests: Sequence[VerificationTest], results: Iterable[VerificationResult]
) -> list[TraceRow]:
    latest = latest_results(results)
    rows = []
    for requirement in requirements:
        linked = [t for t in tests if requirement.requirement_id in t.requirement_ids]
        outcomes = {t.test_id: (latest[t.test_id].outcome if t.test_id in latest else None) for t in linked}
        rows.append(
            TraceRow(
                requirement_id=requirement.requirement_id,
                test_ids=tuple(t.test_id for t in linked),
                scopes=tuple(sorted({t.scope for t in linked})),
                outcomes=outcomes,
                status=roll_up(list(outcomes.values())),
            )
        )
    return rows


def _junit_key(node_id: str) -> tuple[str, str]:
    """``tests/unit/test_x.py::TestY::test_z`` -> (``tests.unit.test_x.TestY``, ``test_z``)."""
    path, _, rest = node_id.partition("::")
    parts = rest.split("::") if rest else []
    if not path.endswith(".py") or not parts:
        raise ValueError(f"procedure {node_id!r} is not a pytest node id (path.py::test)")
    module = path[: -len(".py")].replace("/", ".")
    return ".".join([module, *parts[:-1]]), parts[-1]


def results_from_junit(report: Path, tests: Sequence[VerificationTest], *, evaluated_at: datetime) -> list[VerificationResult]:
    """Map a ``pytest --junitxml`` report to results for tests whose procedure is a pytest node id.

    All parametrizations of a referenced test must pass. Referenced tests absent from the
    report are NOT_EXECUTED; all-skipped tests are NOT_EXECUTED.
    """
    try:
        root = ET.parse(report).getroot()
    except (ET.ParseError, OSError) as exc:
        raise ArtifactIntegrityError(f"cannot read JUnit report {report}: {exc}") from exc
    cases: dict[tuple[str, str], list[str]] = {}
    for case in root.iter("testcase"):
        name = case.get("name", "").split("[", 1)[0]
        state = "pass"
        if case.find("failure") is not None or case.find("error") is not None:
            state = "fail"
        elif case.find("skipped") is not None:
            state = "skipped"
        cases.setdefault((case.get("classname", ""), name), []).append(state)

    evidence = (EvidenceRef(kind="test_report", ref=str(report.resolve()), sha256=sha256_file(report)),)
    results = []
    for test in tests:
        try:
            key = _junit_key(test.procedure)
        except ValueError:
            continue  # not an automated pytest procedure (inspection, analysis, ...)
        states = cases.get(key, [])
        if not states:
            outcome, notes = VerificationOutcome.NOT_EXECUTED, "test not present in report"
        elif "fail" in states:
            outcome, notes = VerificationOutcome.FAIL, f"{states.count('fail')} of {len(states)} cases failed"
        elif all(s == "skipped" for s in states):
            outcome, notes = VerificationOutcome.NOT_EXECUTED, "all cases skipped"
        elif "skipped" in states:
            outcome, notes = VerificationOutcome.INCONCLUSIVE, "some cases skipped"
        else:
            outcome, notes = VerificationOutcome.PASS, f"{len(states)} case(s) passed"
        results.append(
            VerificationResult(
                test_id=test.test_id,
                outcome=outcome,
                evaluated_at=evaluated_at,
                evidence=evidence,
                notes=notes,
                limitations=test.limitations,
            )
        )
    return results
