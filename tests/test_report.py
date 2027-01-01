import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from acceptancelens.report import (
    ReportError,
    _aggregate_summaries,
    _expected_transitions,
    _html_document,
    _recompute_run,
    report_from_json,
    validate_result_evidence,
)
from acceptancelens.runner import run_audit
from helpers import write_audit_inputs


@pytest.fixture
def actual_audit(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    manifest, output = write_audit_inputs(
        tmp_path,
        "from solution import value\ndef test_value():\n    assert value() == 1\n",
    )
    result = run_audit(manifest, output, trusted_local=True)
    return output, result


def copy_audit(root: Path, destination: Path) -> tuple[Path, dict[str, Any]]:
    shutil.copytree(root, destination)
    path = destination / "results.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return path, data


def save_results(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def test_html_escapes_adversarial_untrusted_text(actual_audit: tuple[Path, dict[str, Any]]) -> None:
    _, results = actual_audit
    results["task_name"] = "<script>alert('x')</script>"
    results["case_results"][0]["suggested_behavioral_check"] = "<img src=x onerror=alert(1)>"
    document = _html_document(results)
    assert "<script>alert('x')</script>" not in document
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;" in document
    assert "&lt;img src=x onerror=alert(1)&gt;" in document


def test_report_separates_observed_verdict_from_correctness(actual_audit: tuple[Path, dict[str, Any]]) -> None:
    _, results = actual_audit
    document = _html_document(results)
    assert "Observed ACCEPT" in document
    assert "Correct accept" in document
    assert "--teal:#075d56" in document
    assert "<table" not in document


def test_report_rejects_modified_raw_log_with_missing_digest(actual_audit: tuple[Path, dict[str, Any]], tmp_path: Path) -> None:
    root, _ = actual_audit
    results_path, results = copy_audit(root, tmp_path / "tampered-log")
    run = results["case_results"][0]["suites"]["suite-1"]["repetitions"][0]
    ref = run["evidence"]["console_path"]
    (results_path.parent / ref).write_text("modified evidence\n", encoding="utf-8")
    run["evidence"].pop("console_sha256")
    save_results(results_path, results)
    with pytest.raises(ReportError, match="path/digest pair is incomplete"):
        validate_result_evidence(results, results_path.parent)


def test_report_rejects_escaping_evidence_reference(actual_audit: tuple[Path, dict[str, Any]]) -> None:
    root, results = actual_audit
    run = results["case_results"][0]["suites"]["suite-1"]["repetitions"][0]
    run["evidence"]["console_path"] = "../outside.txt"
    with pytest.raises(ReportError, match="unsafe evidence reference"):
        validate_result_evidence(results, root)


@pytest.mark.parametrize("tamper", ["summary", "decision", "missing-run", "duplicate-run", "junit-absent"])
def test_report_recomputes_counts_decisions_and_run_cardinality(
    actual_audit: tuple[Path, dict[str, Any]], tmp_path: Path, tamper: str
) -> None:
    root, _ = actual_audit
    results_path, results = copy_audit(root, tmp_path / tamper)
    case = results["case_results"][0]
    suite_result = case["suites"]["suite-1"]
    run = suite_result["repetitions"][0]
    if tamper == "summary":
        results["suite_summaries"][0]["false_accepts"] = 1
    elif tamper == "decision":
        run["decision"] = "REJECT"
    elif tamper == "missing-run":
        suite_result["repetitions"].clear()
    elif tamper == "duplicate-run":
        suite_result["repetitions"].append(dict(run))
    else:
        run["evidence"]["junit_path"] = None
        run["evidence"]["junit_sha256"] = None
    save_results(results_path, results)
    with pytest.raises(ReportError):
        report_from_json(results_path, results_path.parent / "tampered.html")


def test_valid_report_regenerates_from_actual_results_json(actual_audit: tuple[Path, dict[str, Any]]) -> None:
    root, _ = actual_audit
    html_path, markdown_path = report_from_json(root / "results.json", root / "report.html")
    html_text = html_path.read_text(encoding="utf-8")
    markdown_text = markdown_path.read_text(encoding="utf-8")
    assert "case-1" in markdown_text
    assert "Observed ACCEPT" in html_text
    assert "observed `ACCEPT`" in markdown_text
    assert "pytest-run.json" in markdown_text


def test_report_rejects_relabelled_case_with_recomputed_aggregates_and_unchanged_raw_runs(
    actual_audit: tuple[Path, dict[str, Any]], tmp_path: Path
) -> None:
    root, _ = actual_audit
    results_path, results = copy_audit(root, tmp_path / "relabelled-case")
    raw_hashes_before = {
        path.relative_to(results_path.parent).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (results_path.parent / "evidence").rglob("*")
        if path.is_file()
    }
    suite_ids = [suite["suite_id"] for suite in results["suite_definitions"]]
    results["case_results"][0]["expected_label"] = "INVALID"
    results["suite_summaries"] = _aggregate_summaries(results["case_results"], suite_ids)
    results["ab_comparison"] = _expected_transitions(results["case_results"], suite_ids)
    save_results(results_path, results)
    raw_hashes_after = {
        path.relative_to(results_path.parent).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (results_path.parent / "evidence").rglob("*")
        if path.is_file()
    }
    assert raw_hashes_after == raw_hashes_before
    with pytest.raises(ReportError, match="case snapshot does not match result identity"):
        report_from_json(results_path, results_path.parent / "relabelled.html")


def test_report_regeneration_rebases_raw_evidence_links_outside_result_folder(
    actual_audit: tuple[Path, dict[str, Any]], tmp_path: Path
) -> None:
    root, _ = actual_audit
    output = tmp_path / "separate-report-folder"
    output.mkdir()
    html_path, markdown_path = report_from_json(root / "results.json", output / "audit.html")
    prefix = Path(os.path.relpath(root.resolve(), output.resolve())).as_posix()
    html_text = html_path.read_text(encoding="utf-8")
    markdown_text = markdown_path.read_text(encoding="utf-8")
    target = f'href="{prefix}/evidence/'
    assert target in html_text
    assert target in markdown_text
    first_link = next(value.split('"', 1)[0] for value in html_text.split('href="', 1)[1:])
    linked_file = (output / first_link).resolve()
    assert linked_file.is_relative_to(root.resolve())
    assert linked_file.is_file()


def test_evidence_absence_is_allowed_only_for_recorded_inconclusive_budget_case(tmp_path: Path) -> None:
    suite = {"suite_id": "suite-1", "required_test_ids": ["test_sample::test_value"], "allow_additional_tests": False}
    row = {
        "case_id": "case-1", "suite_id": "suite-1", "repetition": 1,
        "decision": "INCONCLUSIVE", "reason_codes": ["TOTAL_BUDGET_EXHAUSTED"], "exit_code": None,
        "timed_out": False, "log_truncated": False, "leader_exited": False, "cleanup_attempted": False,
        "cleanup_confirmed": None, "cleanup_signal": "none", "pipe_drain_expired": False,
        "elapsed_seconds": 0.0, "run_timeout_seconds": None, "staged_inputs_unchanged": None,
        "test_summary": None, "recorder_summary": None, "evidence": {},
    }
    assert _recompute_run(row, suite, tmp_path, originals_unchanged=True) == (
        "INCONCLUSIVE", ["TOTAL_BUDGET_EXHAUSTED"]
    )
    row["decision"] = "ACCEPT"
    decision, _ = _recompute_run(row, suite, tmp_path, originals_unchanged=True)
    assert decision != row["decision"]
