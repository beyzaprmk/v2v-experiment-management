from datetime import UTC, datetime, timedelta

import pytest
import yaml

from v2v_experiment_manager.domain.enums import VerificationOutcome as O
from v2v_experiment_manager.domain.enums import VerificationScope
from v2v_experiment_manager.errors import ConfigurationError
from v2v_experiment_manager.verification.models import Requirement, VerificationResult, VerificationTest
from v2v_experiment_manager.verification.requirements import load_verification_catalog
from v2v_experiment_manager.verification.traceability import TraceStatus, build_matrix, results_from_junit, roll_up

T0 = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    "outcomes, expected",
    [
        ([], TraceStatus.NOT_COVERED),
        ([O.PASS, O.PASS], TraceStatus.PASS),
        ([O.PASS, O.FAIL, O.INCONCLUSIVE], TraceStatus.FAIL),
        ([O.PASS, O.INCONCLUSIVE], TraceStatus.INCONCLUSIVE),
        ([O.PASS, None], TraceStatus.NOT_EXECUTED),
        ([O.PASS, O.NOT_EXECUTED], TraceStatus.NOT_EXECUTED),
        ([O.NOT_APPLICABLE], TraceStatus.NOT_APPLICABLE),
        ([O.PASS, O.NOT_APPLICABLE], TraceStatus.PASS),
    ],
)
def test_roll_up_never_turns_inconclusive_into_pass(outcomes, expected):
    assert roll_up(outcomes) is expected


def test_matrix_uses_latest_result_per_test():
    requirements = [Requirement(requirement_id=r, title=r, description="d", verification_method="test") for r in ("R1", "R2")]
    tests = [VerificationTest(test_id="T1", title="t", scope="software_verification", method="test",
                              requirement_ids=["R1"], procedure="manual")]
    results = [
        VerificationResult(test_id="T1", outcome=O.FAIL, evaluated_at=T0),
        VerificationResult(test_id="T1", outcome=O.PASS, evaluated_at=T0 + timedelta(hours=1)),
    ]
    rows = {r.requirement_id: r for r in build_matrix(requirements, tests, results)}
    assert rows["R1"].status is TraceStatus.PASS and rows["R1"].scopes == (VerificationScope.SOFTWARE_VERIFICATION,)
    assert rows["R2"].status is TraceStatus.NOT_COVERED


def test_catalog_rejects_unknown_requirement_and_duplicates(tmp_path):
    path = tmp_path / "catalog.yaml"
    requirement = {"requirement_id": "R1", "title": "t", "description": "d", "verification_method": "test"}
    test = {"test_id": "T1", "title": "t", "scope": "software_verification", "method": "test",
            "requirement_ids": ["R9"], "procedure": "p"}
    path.write_text(yaml.safe_dump({"requirements": [requirement], "verification_tests": [test]}))
    with pytest.raises(ConfigurationError, match="unknown requirements"):
        load_verification_catalog(path)
    path.write_text(yaml.safe_dump({"requirements": [requirement, requirement]}))
    with pytest.raises(ConfigurationError, match="duplicate requirement ids"):
        load_verification_catalog(path)


def test_repository_catalog_is_consistent():
    from pathlib import Path

    catalog = load_verification_catalog(Path(__file__).resolve().parents[2] / "configs" / "verification" / "requirements.yaml")
    assert catalog.requirements and catalog.tests
    root = Path(__file__).resolve().parents[2]
    for test in catalog.tests:
        if "::" not in test.procedure:
            continue  # inspection/analysis procedures are not pytest node ids
        file_part, *names = test.procedure.split("::")
        source = (root / file_part).read_text()
        for name in names:  # every referenced class/function must exist in the file
            assert f"def {name}(" in source or f"class {name}" in source, f"{test.test_id}: {name} not in {file_part}"


JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.unit.test_x" name="test_ok"/>
  <testcase classname="tests.unit.test_x" name="test_param[a]"/>
  <testcase classname="tests.unit.test_x" name="test_param[b]"><failure message="boom"/></testcase>
  <testcase classname="tests.unit.test_x" name="test_skip"><skipped/></testcase>
  <testcase classname="tests.unit.test_x.TestGroup" name="test_method"/>
</testsuite></testsuites>"""


def test_junit_import(tmp_path):
    report = tmp_path / "junit.xml"
    report.write_text(JUNIT)

    def t(test_id, procedure):
        return VerificationTest(test_id=test_id, title=test_id, scope="software_verification", method="test",
                                requirement_ids=["R1"], procedure=procedure)

    tests = [
        t("OK", "tests/unit/test_x.py::test_ok"),
        t("PARAM", "tests/unit/test_x.py::test_param"),
        t("SKIP", "tests/unit/test_x.py::test_skip"),
        t("METHOD", "tests/unit/test_x.py::TestGroup::test_method"),
        t("ABSENT", "tests/unit/test_x.py::test_absent"),
        t("MANUAL", "review of docs/x.md"),
    ]
    results = {r.test_id: r for r in results_from_junit(report, tests, evaluated_at=T0)}
    assert results["OK"].outcome is O.PASS
    assert results["PARAM"].outcome is O.FAIL
    assert results["SKIP"].outcome is O.NOT_EXECUTED
    assert results["METHOD"].outcome is O.PASS
    assert results["ABSENT"].outcome is O.NOT_EXECUTED
    assert "MANUAL" not in results
    assert results["OK"].evidence[0].kind == "test_report" and len(results["OK"].evidence[0].sha256) == 64
