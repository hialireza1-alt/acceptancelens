"""Conservative classification of pytest process, phase-recorder and JUnit evidence."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pytest import ExitCode


SUPPORTED_PYTEST_VERSION = "9.2.0"
RECORDER_SCHEMA_VERSION = "1"
MAX_EVIDENCE_BYTES = 256_000


class EvidenceError(ValueError):
    """Evidence is missing, oversized, malformed, or internally inconsistent."""


@dataclass(frozen=True)
class JUnitSummary:
    test_count: int
    failure_count: int
    error_count: int
    skipped_count: int
    test_ids: tuple[str, ...]
    failing_test_ids: tuple[str, ...]
    error_test_ids: tuple[str, ...]
    skipped_test_ids: tuple[str, ...]
    case_statuses: dict[str, str]

    def as_json(self) -> dict[str, object]:
        value = asdict(self)
        value["test_ids"] = list(self.test_ids)
        value["failing_test_ids"] = list(self.failing_test_ids)
        value["error_test_ids"] = list(self.error_test_ids)
        value["skipped_test_ids"] = list(self.skipped_test_ids)
        return value


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def recorder_run_summary(recorder: dict[str, Any]) -> dict[str, Any]:
    reports = recorder.get("reports")
    return {
        "schema_version": recorder.get("schema_version"),
        "pytest_version": recorder.get("pytest_version"),
        "session_started": recorder.get("session_started"),
        "session_finished": recorder.get("session_finished"),
        "session_exit_code": recorder.get("session_exit_code"),
        "collected_test_ids": recorder.get("collected_test_ids"),
        "phase_report_count": len(reports) if isinstance(reports, list) else None,
    }


def parse_junit(path: Path) -> JUnitSummary:
    if not path.is_file():
        raise EvidenceError("JUNIT_MISSING")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise EvidenceError("JUNIT_UNREADABLE") from exc
    if len(data) > MAX_EVIDENCE_BYTES:
        raise EvidenceError("JUNIT_OVERSIZED")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise EvidenceError("JUNIT_MALFORMED") from exc
    if root.tag.rsplit("}", 1)[-1] not in {"testsuite", "testsuites"}:
        raise EvidenceError("JUNIT_WRONG_ROOT")
    testcases = [node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "testcase"]
    suites = [root] if root.tag.rsplit("}", 1)[-1] == "testsuite" else [
        node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "testsuite"
    ]
    try:
        declared_tests = sum(int(suite.attrib["tests"]) for suite in suites)
        declared_failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
        declared_errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
        declared_skipped = sum(int(suite.attrib.get("skipped", "0")) for suite in suites)
    except (KeyError, ValueError) as exc:
        raise EvidenceError("JUNIT_INVALID_COUNTS") from exc

    test_ids: list[str] = []
    failing: list[str] = []
    errors: list[str] = []
    skipped: list[str] = []
    statuses: dict[str, str] = {}
    for case in testcases:
        name = case.attrib.get("name", "")
        classname = case.attrib.get("classname", "")
        if not name:
            raise EvidenceError("JUNIT_TEST_WITHOUT_NAME")
        test_id = f"{classname}::{name}" if classname else name
        test_ids.append(test_id)
        state_tags = [child.tag.rsplit("}", 1)[-1] for child in list(case)]
        meaningful = [tag for tag in state_tags if tag in {"failure", "error", "skipped"}]
        if len(meaningful) > 1:
            raise EvidenceError("JUNIT_MULTIPLE_OUTCOMES")
        if meaningful == ["failure"]:
            status = "failure"
            failing.append(test_id)
        elif meaningful == ["error"]:
            status = "error"
            errors.append(test_id)
        elif meaningful == ["skipped"]:
            status = "skipped"
            skipped.append(test_id)
        else:
            status = "passed"
        statuses[test_id] = status
    if len(set(test_ids)) != len(test_ids):
        raise EvidenceError("JUNIT_DUPLICATE_TEST_ID")
    if (
        declared_tests != len(testcases)
        or declared_failures != len(failing)
        or declared_errors != len(errors)
        or declared_skipped != len(skipped)
    ):
        raise EvidenceError("JUNIT_DECLARED_COUNTS_MISMATCH")
    return JUnitSummary(
        test_count=len(testcases),
        failure_count=len(failing),
        error_count=len(errors),
        skipped_count=len(skipped),
        test_ids=tuple(test_ids),
        failing_test_ids=tuple(failing),
        error_test_ids=tuple(errors),
        skipped_test_ids=tuple(skipped),
        case_statuses=statuses,
    )


def classify_run(
    exit_code: int,
    summary: JUnitSummary,
    required_test_ids: list[str],
    allow_additional_tests: bool,
    recorder: dict[str, Any] | None,
) -> tuple[str, list[str]]:
    reasons: set[str] = set()
    if recorder is None:
        return "INCONCLUSIVE", ["RECORDER_MISSING"]
    if recorder.get("schema_version") != RECORDER_SCHEMA_VERSION:
        reasons.add("RECORDER_SCHEMA_UNSUPPORTED")
    if recorder.get("pytest_version") != SUPPORTED_PYTEST_VERSION:
        reasons.add("RECORDER_PYTEST_VERSION_MISMATCH")
    if recorder.get("session_started") is not True or recorder.get("session_finished") is not True:
        reasons.add("RECORDER_SESSION_INCOMPLETE")
    recorded_exit = recorder.get("session_exit_code")
    if type(recorded_exit) is not int or recorded_exit != exit_code:
        reasons.add("RECORDER_EXIT_CONFLICT")
    if recorder.get("internal_errors"):
        reasons.add("PYTEST_INTERNAL_ERROR")
    if recorder.get("collection_events"):
        reasons.add("COLLECTION_ERROR_OR_SKIP")

    collected = recorder.get("collected_test_ids")
    events = recorder.get("reports")
    if not isinstance(collected, list) or not all(isinstance(item, str) for item in collected):
        reasons.add("RECORDER_INVENTORY_INVALID")
        collected = []
    if len(set(collected)) != len(collected):
        reasons.add("RECORDER_DUPLICATE_TEST_ID")
    if summary.test_count == 0:
        reasons.add("ZERO_TESTS")
    xml_ids = set(summary.test_ids)
    recorder_ids = set(collected)
    if xml_ids != recorder_ids:
        reasons.add("RECORDER_JUNIT_INVENTORY_CONFLICT")
    missing = sorted(set(required_test_ids) - recorder_ids)
    additional = sorted(recorder_ids - set(required_test_ids))
    if missing:
        reasons.add("REQUIRED_TESTS_MISSING")
    if additional and not allow_additional_tests:
        reasons.add("UNEXPECTED_TESTS_PRESENT")

    if not isinstance(events, list):
        reasons.add("RECORDER_REPORTS_INVALID")
        events = []
    phase_rows: dict[str, dict[str, dict[str, Any]]] = {}
    for event in events:
        if not isinstance(event, dict):
            reasons.add("RECORDER_REPORTS_INVALID")
            continue
        nodeid = event.get("nodeid")
        when = event.get("when")
        outcome = event.get("outcome")
        if not isinstance(nodeid, str) or when not in {"setup", "call", "teardown"} or outcome not in {"passed", "failed", "skipped"}:
            reasons.add("RECORDER_REPORT_FACT_INVALID")
            continue
        phases = phase_rows.setdefault(nodeid, {})
        if when in phases:
            reasons.add("RECORDER_DUPLICATE_PHASE")
            continue
        phases[when] = event

    if set(phase_rows) - recorder_ids:
        reasons.add("RECORDER_UNCOLLECTED_REPORT")
    for test_id in recorder_ids:
        phases = phase_rows.get(test_id, {})
        setup = phases.get("setup")
        if setup is None:
            reasons.add("RECORDER_SETUP_REPORT_MISSING")
            continue
        setup_outcome = setup["outcome"]
        if setup_outcome == "passed":
            if "call" not in phases or "teardown" not in phases:
                reasons.add("RECORDER_REPORT_PHASE_MISSING")
        call = phases.get("call")
        expected_status = "passed"
        for event in phases.values():
            strict_xpass = (
                event["when"] == "call"
                and event["outcome"] == "failed"
                and event.get("xfail_marker_present") is True
                and event.get("exception_type") is None
            )
            if event.get("wasxfail") is not None or strict_xpass:
                reasons.add("XFAIL_OR_XPASS_PRESENT")
            if event["outcome"] == "skipped":
                reasons.add("SKIP_OR_XFAIL_PRESENT")
                expected_status = "skipped"
            elif event["outcome"] == "failed":
                expected_status = "error" if event["when"] in {"setup", "teardown"} else "failure"
                if strict_xpass:
                    continue
                if event["when"] != "call" or event.get("assertion_failure") is not True:
                    reasons.add("TEST_EXCEPTION_OR_INFRA_FAILURE")
                else:
                    reasons.add("BEHAVIORAL_ASSERTION_FAILURE_PRESENT")
        if call and call.get("wasxfail") is not None and call["outcome"] in {"passed", "failed"}:
            reasons.add("XFAIL_OR_XPASS_PRESENT")
        observed_junit = summary.case_statuses.get(test_id)
        if observed_junit is None:
            reasons.add("RECORDER_JUNIT_INVENTORY_CONFLICT")
        elif observed_junit != expected_status and not (
            expected_status == "error" and observed_junit == "failure"
        ):
            reasons.add("RECORDER_JUNIT_OUTCOME_CONFLICT")

    if summary.error_count:
        reasons.add("JUNIT_ERROR_PRESENT")
    if summary.skipped_count:
        reasons.add("SKIP_OR_XFAIL_PRESENT")
    if not reasons and exit_code == int(ExitCode.OK):
        return "ACCEPT", ["COMPLETE_SUCCESSFUL_RUN"]
    if reasons:
        ordered = sorted(reasons)
        if reasons == {"BEHAVIORAL_ASSERTION_FAILURE_PRESENT"} and exit_code == int(ExitCode.TESTS_FAILED):
            return "REJECT", ["ORDINARY_ASSERTION_FAILURE"]
        return "INCONCLUSIVE", ordered
    if exit_code == int(ExitCode.TESTS_FAILED) and summary.failure_count:
        return "REJECT", ["ORDINARY_ASSERTION_FAILURE"]
    if exit_code == int(ExitCode.NO_TESTS_COLLECTED):
        return "INCONCLUSIVE", ["NO_TESTS_COLLECTED"]
    if exit_code == int(ExitCode.MAX_WARNINGS_ERROR):
        return "INCONCLUSIVE", ["MAX_WARNINGS_EXIT"]
    if exit_code == int(ExitCode.INTERRUPTED):
        return "INCONCLUSIVE", ["RUN_INTERRUPTED"]
    if exit_code == int(ExitCode.INTERNAL_ERROR):
        return "INCONCLUSIVE", ["PYTEST_INTERNAL_ERROR"]
    if exit_code == int(ExitCode.USAGE_ERROR):
        return "INCONCLUSIVE", ["PYTEST_USAGE_OR_COLLECTION_ERROR"]
    return "INCONCLUSIVE", ["UNKNOWN_PYTEST_EXIT_CODE"]
