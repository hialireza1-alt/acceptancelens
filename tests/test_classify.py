from pathlib import Path
from typing import Any

import pytest

from acceptancelens.classify import EvidenceError, classify_run, parse_junit


TEST_ID = "test_sample::test_value"


def write_junit(tmp_path: Path, cases: str, *, tests: int, failures: int = 0, errors: int = 0, skipped: int = 0) -> Path:
    path = tmp_path / "junit.xml"
    path.write_text(
        f'<testsuites><testsuite name="pytest" tests="{tests}" failures="{failures}" errors="{errors}" skipped="{skipped}">{cases}</testsuite></testsuites>',
        encoding="utf-8",
    )
    return path


def make_recorder(
    outcome: str = "passed",
    exit_code: int = 0,
    *,
    when: str = "call",
    wasxfail: str | None = None,
    assertion_failure: bool = False,
    exception_type: str | None = None,
    collected: list[str] | None = None,
) -> dict[str, Any]:
    rows = [
        {"nodeid": TEST_ID, "when": "setup", "outcome": "passed", "wasxfail": None, "assertion_failure": False},
        {
            "nodeid": TEST_ID,
            "when": when,
            "outcome": outcome,
            "wasxfail": wasxfail,
            "xfail_marker_present": wasxfail is not None,
            "assertion_failure": assertion_failure,
            "exception_type": exception_type,
        },
        {"nodeid": TEST_ID, "when": "teardown", "outcome": "passed", "wasxfail": None, "assertion_failure": False},
    ]
    return {
        "schema_version": "1",
        "pytest_version": "9.2.0",
        "session_started": True,
        "session_finished": True,
        "session_exit_code": exit_code,
        "collected_test_ids": collected or [TEST_ID],
        "collection_events": [],
        "reports": rows,
        "internal_errors": [],
    }


def classify(path: Path, exit_code: int, recorder: dict[str, Any] | None = None) -> tuple[str, list[str]]:
    return classify_run(exit_code, parse_junit(path), [TEST_ID], False, recorder or make_recorder(exit_code=exit_code))


def test_complete_success_is_accept(tmp_path: Path) -> None:
    path = write_junit(tmp_path, f'<testcase classname="test_sample" name="test_value"/>', tests=1)
    assert classify(path, 0)[0] == "ACCEPT"


def test_ordinary_assertion_failure_is_reject(tmp_path: Path) -> None:
    path = write_junit(
        tmp_path,
        '<testcase classname="test_sample" name="test_value"><failure message="assertion">expected</failure></testcase>',
        tests=1,
        failures=1,
    )
    recorder = make_recorder("failed", 1, assertion_failure=True, exception_type="builtins.AssertionError")
    assert classify(path, 1, recorder) == ("REJECT", ["ORDINARY_ASSERTION_FAILURE"])


@pytest.mark.parametrize(
    ("exit_code", "xml", "counts", "recorder_outcome", "expected_reason"),
    [
        (0, '<testcase classname="test_sample" name="test_value"><failure message="x">x</failure></testcase>', {"failures": 1}, "failed", "INCONCLUSIVE"),
        (1, '<testcase classname="test_sample" name="test_value"/>', {}, "passed", "INCONCLUSIVE"),
        (2, '<testcase classname="test_sample" name="test_value"/>', {}, "passed", "RUN_INTERRUPTED"),
        (3, '<testcase classname="test_sample" name="test_value"/>', {}, "passed", "PYTEST_INTERNAL_ERROR"),
        (4, '<testcase classname="test_sample" name="test_value"/>', {}, "passed", "PYTEST_USAGE_OR_COLLECTION_ERROR"),
        (6, '<testcase classname="test_sample" name="test_value"/>', {}, "passed", "MAX_WARNINGS_EXIT"),
    ],
)
def test_conflicting_and_infrastructure_exit_codes_are_inconclusive(
    tmp_path: Path, exit_code: int, xml: str, counts: dict[str, int], recorder_outcome: str, expected_reason: str
) -> None:
    path = write_junit(tmp_path, xml, tests=1, **counts)
    event = make_recorder(recorder_outcome, exit_code, assertion_failure=recorder_outcome == "failed")
    decision, reasons = classify(path, exit_code, event)
    assert decision == "INCONCLUSIVE"
    assert expected_reason == "INCONCLUSIVE" or expected_reason in reasons


def test_xfail_and_ordinary_skip_are_inconclusive_without_message_guessing(tmp_path: Path) -> None:
    xfail_xml = write_junit(
        tmp_path,
        '<testcase classname="test_sample" name="test_value"><skipped type="pytest.xfail" message="not used for classification"/></testcase>',
        tests=1,
        skipped=1,
    )
    xfail = make_recorder("skipped", 0, wasxfail="expected failure")
    assert classify(xfail_xml, 0, xfail)[0] == "INCONCLUSIVE"

    skip_xml = write_junit(
        tmp_path,
        '<testcase classname="test_sample" name="test_value"><skipped message="operator skip"/></testcase>',
        tests=1,
        skipped=1,
    )
    skip = make_recorder("skipped", 0, when="setup")
    assert classify(skip_xml, 0, skip)[0] == "INCONCLUSIVE"


@pytest.mark.parametrize(("outcome", "exit_code"), [("passed", 0), ("failed", 1)])
def test_nonstrict_and_strict_xpass_are_inconclusive(tmp_path: Path, outcome: str, exit_code: int) -> None:
    xml = write_junit(
        tmp_path,
        '<testcase classname="test_sample" name="test_value"/>'
        if outcome == "passed"
        else '<testcase classname="test_sample" name="test_value"><failure message="strict xpass">x</failure></testcase>',
        tests=1,
        failures=int(outcome == "failed"),
    )
    recorder = make_recorder(outcome, exit_code, wasxfail="expected failure")
    assert classify(xml, exit_code, recorder)[0] == "INCONCLUSIVE"


def test_test_side_runtime_error_and_mixed_infrastructure_failure_are_inconclusive(tmp_path: Path) -> None:
    path = write_junit(
        tmp_path,
        '<testcase classname="test_sample" name="test_value"><failure message="RuntimeError">dependency unavailable</failure></testcase>',
        tests=1,
        failures=1,
    )
    recorder = make_recorder("failed", 1, exception_type="builtins.RuntimeError")
    assert classify(path, 1, recorder)[0] == "INCONCLUSIVE"

    mixed = make_recorder("failed", 1, assertion_failure=True, exception_type="builtins.AssertionError")
    mixed["collected_test_ids"] = [TEST_ID, "test_sample::test_other"]
    mixed["reports"].extend(
        [
            {"nodeid": "test_sample::test_other", "when": "setup", "outcome": "passed"},
            {"nodeid": "test_sample::test_other", "when": "call", "outcome": "failed", "assertion_failure": False, "exception_type": "builtins.RuntimeError"},
            {"nodeid": "test_sample::test_other", "when": "teardown", "outcome": "passed"},
        ]
    )
    assert classify(path, 1, mixed)[0] == "INCONCLUSIVE"


def test_missing_or_conflicting_recorder_facts_are_inconclusive(tmp_path: Path) -> None:
    path = write_junit(tmp_path, f'<testcase classname="test_sample" name="test_value"/>', tests=1)
    assert classify_run(0, parse_junit(path), [TEST_ID], False, None) == ("INCONCLUSIVE", ["RECORDER_MISSING"])
    conflict = make_recorder(exit_code=1)
    decision, reasons = classify_run(0, parse_junit(path), [TEST_ID], False, conflict)
    assert decision == "INCONCLUSIVE"
    assert "RECORDER_EXIT_CONFLICT" in reasons


def test_required_test_missing_and_unexpected_inventory_are_inconclusive(tmp_path: Path) -> None:
    path = write_junit(tmp_path, '<testcase classname="test_sample" name="test_other"/>', tests=1)
    recorder = make_recorder(collected=["test_sample::test_other"])
    decision, reasons = classify_run(0, parse_junit(path), [TEST_ID], False, recorder)
    assert decision == "INCONCLUSIVE"
    assert "REQUIRED_TESTS_MISSING" in reasons
    assert "UNEXPECTED_TESTS_PRESENT" in reasons


def test_malformed_missing_oversized_and_inconsistent_junit_are_rejected(tmp_path: Path) -> None:
    missing = tmp_path / "missing.xml"
    with pytest.raises(EvidenceError, match="JUNIT_MISSING"):
        parse_junit(missing)
    malformed = tmp_path / "malformed.xml"
    malformed.write_text("<testsuite", encoding="utf-8")
    with pytest.raises(EvidenceError, match="JUNIT_MALFORMED"):
        parse_junit(malformed)
    oversized = tmp_path / "oversized.xml"
    oversized.write_bytes(b" " * 256_001)
    with pytest.raises(EvidenceError, match="JUNIT_OVERSIZED"):
        parse_junit(oversized)
    mismatch = write_junit(tmp_path, f'<testcase classname="test_sample" name="test_value"/>', tests=2)
    with pytest.raises(EvidenceError, match="JUNIT_DECLARED_COUNTS_MISMATCH"):
        parse_junit(mismatch)
