"""Offline, evidence-recomputed Markdown and self-contained HTML reports."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import pytest

from .classify import SUPPORTED_PYTEST_VERSION, EvidenceError, classify_run, parse_junit, recorder_run_summary
from .snapshot import canonical_json, snapshot_payload_from_results


class ReportError(ValueError):
    """The result JSON or its evidence references cannot be trusted."""


_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_DECISIONS = {"ACCEPT", "REJECT", "INCONCLUSIVE"}


def _safe_ref(root: Path, value: str) -> Path:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ReportError("unsafe evidence reference")
    win = PureWindowsPath(value)
    parts = value.split("/")
    rel = PurePosixPath(value)
    if win.drive or win.is_absolute() or rel.is_absolute() or any(part in {"", ".", ".."} for part in parts):
        raise ReportError(f"unsafe evidence reference: {value}")
    current = root
    for part in parts:
        current = current / part
        try:
            mode = current.lstat().st_mode
        except OSError as exc:
            raise ReportError(f"evidence reference does not resolve to a regular file: {value}") from exc
        if current.is_symlink():
            raise ReportError(f"symlink in evidence reference: {value}")
    if not current.is_file():
        raise ReportError(f"evidence reference does not resolve to a regular file: {value}")
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(root.resolve(strict=True)):
        raise ReportError(f"evidence reference escapes report directory: {value}")
    return resolved


def _evidence_file(results_root: Path, evidence: dict[str, Any], path_key: str, digest_key: str) -> Path | None:
    ref = evidence.get(path_key)
    digest = evidence.get(digest_key)
    if ref is None and digest is None:
        return None
    if ref is None or not isinstance(digest, str) or not _DIGEST_RE.fullmatch(digest):
        raise ReportError(f"required path/digest pair is incomplete: {path_key}")
    target = _safe_ref(results_root, ref)
    if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise ReportError(f"evidence digest mismatch: {ref}")
    return target


def _load_json(path: Path, context: str) -> dict[str, Any]:
    def no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ReportError(f"duplicate JSON key in {context}: {key}")
            result[key] = value
        return result

    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicate_keys)
    except ReportError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReportError(f"cannot read {context}: {exc}") from exc
    if not isinstance(value, dict):
        raise ReportError(f"{context} root must be an object")
    return value


def _valid_string_list(value: Any, context: str, *, nonempty: bool = True) -> list[str]:
    if not isinstance(value, list) or (nonempty and not value) or any(not isinstance(item, str) or not item for item in value):
        raise ReportError(f"invalid {context}")
    if len(set(value)) != len(value):
        raise ReportError(f"duplicate value in {context}")
    return value


def _identity(run: dict[str, Any]) -> dict[str, Any]:
    return {"case_id": run["case_id"], "suite_id": run["suite_id"], "repetition": run["repetition"]}


def _validate_command(command: dict[str, Any], run: dict[str, Any], suite: dict[str, Any], evidence: dict[str, Any]) -> None:
    if command.get("identity") != _identity(run):
        raise ReportError("command/run identity conflict")
    if command.get("expected_test_ids") != suite["required_test_ids"]:
        raise ReportError("command/suite required test IDs conflict")
    if command.get("allow_additional_tests") is not suite["allow_additional_tests"]:
        raise ReportError("command/suite additional-test policy conflict")
    timeout = command.get("timeout_seconds")
    if type(timeout) not in {int, float} or timeout <= 0 or run.get("run_timeout_seconds") != timeout:
        raise ReportError("command/run timeout conflict")
    argv = command.get("argv")
    if not isinstance(argv, list) or not all(isinstance(item, str) for item in argv):
        raise ReportError("command argv is invalid")
    if not any(argv[index:index + 2] == ["-m", "pytest"] for index in range(max(0, len(argv) - 1))):
        raise ReportError("command does not identify pytest execution")
    if "acceptancelens.pytest_recorder" not in argv or "--junitxml" not in argv:
        raise ReportError("command is missing the required recorder or JUnit output")
    cwd = command.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        raise ReportError("command working directory is invalid")
    output_root = command.get("output_root")
    if not isinstance(output_root, str) or not Path(output_root).is_absolute():
        raise ReportError("command output root is invalid")
    run_dir = f"{run['case_id']}__{run['suite_id']}__r{run['repetition']:02d}"
    expected_junit = Path(output_root) / "evidence" / run_dir / "junit.xml"
    expected_recorder = Path(output_root) / "evidence" / run_dir / "pytest-run.json"
    if command.get("junit_path") != str(expected_junit) or command.get("pytest_run_path") != str(expected_recorder):
        raise ReportError("command evidence paths conflict with run identity")
    if evidence.get("junit_path") is not None:
        if str(Path(output_root) / evidence["junit_path"]) != str(expected_junit):
            raise ReportError("JUnit reference conflicts with command facts")
    if evidence.get("pytest_run_path") is not None:
        if str(Path(output_root) / evidence["pytest_run_path"]) != str(expected_recorder):
            raise ReportError("recorder reference conflicts with command facts")
    junit_arg = argv[argv.index("--junitxml") + 1] if "--junitxml" in argv and argv.index("--junitxml") + 1 < len(argv) else None
    if junit_arg != str(expected_junit):
        raise ReportError("pytest XML argument conflicts with command facts")
    process_outcome = command.get("process_outcome")
    process_fields = (
        "exit_code",
        "timed_out",
        "leader_exited",
        "cleanup_attempted",
        "cleanup_confirmed",
        "cleanup_signal",
        "pipe_drain_expired",
        "process_group_check_supported",
        "process_group_checked_after_leader_exit",
        "surviving_process_group_detected",
    )
    if not isinstance(process_outcome, dict) or any(process_outcome.get(key) != run.get(key) for key in process_fields):
        raise ReportError("command/process outcome conflict")


def _recompute_run(
    run: dict[str, Any],
    suite: dict[str, Any],
    result_root: Path,
    *,
    originals_unchanged: bool,
) -> tuple[str, list[str]]:
    required_fields = {
        "case_id", "suite_id", "repetition", "decision", "reason_codes", "exit_code", "timed_out",
        "log_truncated", "leader_exited", "cleanup_attempted", "cleanup_confirmed", "cleanup_signal",
        "pipe_drain_expired", "elapsed_seconds", "run_timeout_seconds", "staged_inputs_unchanged",
        "test_summary", "recorder_summary", "evidence",
    }
    if not required_fields.issubset(run):
        raise ReportError("run row is missing required structured facts")
    if run["decision"] not in _DECISIONS or not isinstance(run["reason_codes"], list) or not all(isinstance(x, str) for x in run["reason_codes"]):
        raise ReportError("run decision or reason codes are invalid")
    evidence = run["evidence"]
    if not isinstance(evidence, dict):
        raise ReportError("run evidence object is invalid")
    pairs = (
        ("console_path", "console_sha256"),
        ("raw_console_path", "raw_console_sha256"),
        ("command_path", "command_sha256"),
        ("pytest_run_path", "pytest_run_sha256"),
        ("junit_path", "junit_sha256"),
        ("runner_error_path", "runner_error_sha256"),
    )
    evidence_files = {path_key: _evidence_file(result_root, evidence, path_key, digest_key) for path_key, digest_key in pairs}

    exit_code = run["exit_code"]
    if exit_code is not None and type(exit_code) is not int:
        raise ReportError("run exit code is invalid")
    reasons: list[str]
    if exit_code is None:
        if run["reason_codes"] == ["TOTAL_BUDGET_EXHAUSTED"] and not any(evidence.values()):
            reasons = ["TOTAL_BUDGET_EXHAUSTED"]
        elif "RUNNER_ERROR" in run["reason_codes"] and evidence_files["runner_error_path"] is not None:
            reasons = ["RUNNER_ERROR"]
        else:
            raise ReportError("evidence-absent run is not justified by an inconclusive reason")
        if not originals_unchanged:
            reasons = sorted(set(reasons + ["ORIGINAL_INPUTS_CHANGED"]))
        return "INCONCLUSIVE", reasons

    for path_key in ("console_path", "raw_console_path", "command_path"):
        if evidence_files[path_key] is None:
            raise ReportError(f"attempted run is missing required evidence: {path_key}")
    process_group_fields = (
        "process_group_check_supported",
        "process_group_checked_after_leader_exit",
        "surviving_process_group_detected",
    )
    if any(key not in run for key in process_group_fields):
        raise ReportError("run row is missing process-group outcome facts")
    if any(type(run[key]) is not bool for key in (
        "timed_out", "log_truncated", "leader_exited", "cleanup_attempted", "pipe_drain_expired",
        "process_group_check_supported", "process_group_checked_after_leader_exit", "surviving_process_group_detected",
    )):
        raise ReportError("process outcome flags are invalid")
    if run["cleanup_confirmed"] is not None and type(run["cleanup_confirmed"]) is not bool:
        raise ReportError("process cleanup confirmation is invalid")
    if not isinstance(run["cleanup_signal"], str):
        raise ReportError("process cleanup signal is invalid")
    elapsed = run["elapsed_seconds"]
    timeout = run["run_timeout_seconds"]
    if type(elapsed) not in {int, float} or elapsed < 0 or type(timeout) not in {int, float} or timeout <= 0:
        raise ReportError("process timing facts are invalid")
    command = _load_json(evidence_files["command_path"], "command evidence")
    _validate_command(command, run, suite, evidence)
    if run["leader_exited"] is not (exit_code is not None):
        raise ReportError("leader-exit fact conflicts with process exit code")

    raw_log = evidence_files["raw_console_path"].read_bytes()
    sanitized = raw_log.replace(command["cwd"].encode("utf-8"), b"<isolated-workspace>")
    sanitized = sanitized.replace(command["output_root"].encode("utf-8"), b"<audit-output>")
    if sanitized != evidence_files["console_path"].read_bytes():
        raise ReportError("sanitized console does not match raw console evidence")

    staged_unchanged = run["staged_inputs_unchanged"]
    if staged_unchanged is not None and type(staged_unchanged) is not bool:
        raise ReportError("staged-input integrity fact is invalid")
    if staged_unchanged is False:
        decision, reasons = "INCONCLUSIVE", ["STAGED_INPUTS_MUTATED"]
    elif run["timed_out"]:
        if run["cleanup_attempted"] is not True:
            raise ReportError("timed-out run lacks a cleanup attempt")
        if elapsed < timeout - 0.1:
            raise ReportError("timeout fact conflicts with measured elapsed time")
        reasons = ["TIMEOUT"]
        if run["surviving_process_group_detected"]:
            reasons.append("DESCENDANT_REMAINS_AFTER_LEADER_EXIT")
        if run["cleanup_confirmed"] is not True:
            reasons.append("CLEANUP_UNCERTAIN")
        if run["pipe_drain_expired"] is True:
            reasons.append("PIPE_DRAIN_DEADLINE_REACHED")
        decision = "INCONCLUSIVE"
    elif run["surviving_process_group_detected"]:
        decision, reasons = "INCONCLUSIVE", ["DESCENDANT_REMAINS_AFTER_LEADER_EXIT"]
        if run["cleanup_confirmed"] is not True:
            reasons.append("CLEANUP_UNCERTAIN")
    elif exit_code is not None and not run["process_group_check_supported"]:
        decision, reasons = "INCONCLUSIVE", ["PROCESS_GROUP_CHECK_UNSUPPORTED"]
    elif exit_code is not None and not run["process_group_checked_after_leader_exit"]:
        decision, reasons = "INCONCLUSIVE", ["PROCESS_GROUP_CHECK_NOT_COMPLETED"]
    elif run["log_truncated"]:
        decision, reasons = "INCONCLUSIVE", ["LOG_TRUNCATED"]
    else:
        if elapsed > timeout + 0.25:
            raise ReportError("non-timeout fact conflicts with measured elapsed time")
        junit_path = evidence_files["junit_path"]
        recorder_path = evidence_files["pytest_run_path"]
        if junit_path is None:
            if run["test_summary"] is not None or "JUNIT_MISSING" not in run["reason_codes"]:
                raise ReportError("missing JUnit evidence is not justified by an inconclusive reason")
            decision, reasons = "INCONCLUSIVE", ["JUNIT_MISSING"]
        else:
            try:
                junit = parse_junit(junit_path)
            except EvidenceError as exc:
                if run["test_summary"] is not None or str(exc) not in run["reason_codes"]:
                    raise ReportError(f"JUnit fact conflicts with run record: {exc}") from exc
                junit = None
                decision, reasons = "INCONCLUSIVE", [str(exc)]
            if junit is not None and run["test_summary"] != junit.as_json():
                raise ReportError("stored JUnit summary conflicts with raw XML")
            if junit is not None:
                if recorder_path is None:
                    if run["recorder_summary"] is not None or not any("RECORDER" in x for x in run["reason_codes"]):
                        raise ReportError("missing phase recorder evidence is not justified by an inconclusive reason")
                    decision, reasons = "INCONCLUSIVE", [x for x in run["reason_codes"] if "RECORDER" in x]
                else:
                    recorder = _load_json(recorder_path, "pytest phase recorder evidence")
                    if recorder.get("identity") != _identity(run):
                        raise ReportError("recorder/run identity conflict")
                    if run["recorder_summary"] != recorder_run_summary(recorder):
                        raise ReportError("stored recorder summary conflicts with raw recorder evidence")
                    decision, reasons = classify_run(
                        exit_code,
                        junit,
                        suite["required_test_ids"],
                        suite["allow_additional_tests"],
                        recorder,
                    )
    if not originals_unchanged:
        decision = "INCONCLUSIVE"
        reasons = sorted(set(reasons + ["ORIGINAL_INPUTS_CHANGED"]))
    return decision, reasons


def _aggregate_summaries(cases: list[dict[str, Any]], suite_ids: list[str]) -> list[dict[str, Any]]:
    summaries = []
    for suite_id in suite_ids:
        cells = {
            "valid_accept": 0,
            "valid_reject": 0,
            "valid_inconclusive": 0,
            "invalid_accept": 0,
            "invalid_reject": 0,
            "invalid_inconclusive": 0,
        }
        false_rejects = false_accepts = unresolved_valid = unresolved_invalid = 0
        for case in cases:
            expected = case["expected_label"].lower()
            observed = case["suites"][suite_id]["observed_decision"].lower()
            cells[f"{expected}_{observed}"] += 1
            false_rejects += int(expected == "valid" and observed == "reject")
            false_accepts += int(expected == "invalid" and observed == "accept")
            unresolved_valid += int(expected == "valid" and observed == "inconclusive")
            unresolved_invalid += int(expected == "invalid" and observed == "inconclusive")
        planned_valid = sum(case["expected_label"] == "VALID" for case in cases)
        planned_invalid = sum(case["expected_label"] == "INVALID" for case in cases)
        assessed_valid = planned_valid - unresolved_valid
        assessed_invalid = planned_invalid - unresolved_invalid
        summaries.append(
            {
                "suite_id": suite_id,
                "planned_cases": len(cases),
                "planned_valid": planned_valid,
                "planned_invalid": planned_invalid,
                "assessed_valid": assessed_valid,
                "assessed_invalid": assessed_invalid,
                "assessed_fraction_valid": assessed_valid / planned_valid if planned_valid else None,
                "assessed_fraction_invalid": assessed_invalid / planned_invalid if planned_invalid else None,
                "false_rejects": false_rejects,
                "false_reject_rate": false_rejects / assessed_valid if assessed_valid else None,
                "false_accepts": false_accepts,
                "false_accept_rate": false_accepts / assessed_invalid if assessed_invalid else None,
                "unresolved_valid": unresolved_valid,
                "unresolved_invalid": unresolved_invalid,
                "matrix": cells,
            }
        )
    return summaries


def _expected_transitions(cases: list[dict[str, Any]], suite_ids: list[str]) -> dict[str, Any]:
    if len(suite_ids) != 2:
        return {"comparable": False, "reason": "A/B comparison requires exactly two suites", "transitions": []}
    left, right = suite_ids
    return {
        "comparable": True,
        "reason": "same frozen case manifest and runner policy",
        "transitions": [
            {
                "case_id": case["case_id"],
                "expected_label": case["expected_label"],
                "suite_a": left,
                "suite_a_decision": case["suites"][left]["observed_decision"],
                "suite_b": right,
                "suite_b_decision": case["suites"][right]["observed_decision"],
                "transition": f"{case['suites'][left]['observed_decision']} -> {case['suites'][right]['observed_decision']}",
            }
            for case in cases
        ],
    }


def _validate_result_schema(results: dict[str, Any], result_root: Path) -> None:
    required = {
        "schema_version", "product_version", "run_id", "started_at", "elapsed_seconds", "environment", "pytest_policy",
        "audit_id", "task_id", "task_name", "contract_path", "requirements", "suite_definitions", "inputs",
        "input_fingerprint", "input_integrity", "limits", "planned_runs", "completed_runs", "case_results",
        "suite_summaries", "ab_comparison", "audit_status", "caveats", "case_snapshot",
    }
    if not required.issubset(results) or results.get("schema_version") != "0.3":
        raise ReportError("unsupported or incomplete results schema")
    if results["product_version"] != "0.1.2" or not isinstance(results["run_id"], str) or not results["run_id"]:
        raise ReportError("results product identity is invalid")
    if not isinstance(results["task_name"], str) or not isinstance(results["task_id"], str) or not isinstance(results["audit_id"], str):
        raise ReportError("results task identity is invalid")
    if not isinstance(results["environment"], dict) or not isinstance(results["pytest_policy"], dict) or results["pytest_policy"].get("supported_version") != "9.2.0":
        raise ReportError("results environment or pytest policy is invalid")
    if not isinstance(results["limits"], dict) or type(results["limits"].get("repetitions")) is not int or results["limits"]["repetitions"] not in {1, 2}:
        raise ReportError("results repetition limit is invalid")
    repetitions = results["limits"]["repetitions"]
    requirements = results["requirements"]
    if not isinstance(requirements, list) or not requirements:
        raise ReportError("results requirements are invalid")
    requirement_ids = []
    for requirement in requirements:
        if not isinstance(requirement, dict) or not isinstance(requirement.get("id"), str) or not isinstance(requirement.get("text"), str):
            raise ReportError("results requirement row is invalid")
        requirement_ids.append(requirement["id"])
    if len(requirement_ids) != len(set(requirement_ids)):
        raise ReportError("duplicate results requirement ID")

    suites = results["suite_definitions"]
    if not isinstance(suites, list) or not 1 <= len(suites) <= 2:
        raise ReportError("results suite definitions are invalid")
    suite_ids = []
    suites_by_id = {}
    for suite in suites:
        if not isinstance(suite, dict) or not isinstance(suite.get("suite_id"), str):
            raise ReportError("results suite row is invalid")
        suite_id = suite["suite_id"]
        if suite_id in suites_by_id:
            raise ReportError("duplicate results suite ID")
        ids = _valid_string_list(suite.get("required_test_ids"), f"required test IDs for {suite_id}")
        if type(suite.get("allow_additional_tests")) is not bool:
            raise ReportError("suite additional-test policy is invalid")
        suite_ids.append(suite_id)
        suites_by_id[suite_id] = {**suite, "required_test_ids": ids}

    cases = results["case_results"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= 20:
        raise ReportError("results case rows are invalid")
    case_ids = []
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("case_id"), str) or case.get("expected_label") not in {"VALID", "INVALID"}:
            raise ReportError("results case identity or label is invalid")
        case_ids.append(case["case_id"])
        affected = _valid_string_list(case.get("affected_requirement_ids"), "affected requirement IDs")
        if not set(affected).issubset(set(requirement_ids)):
            raise ReportError("case refers to an unknown requirement")
        if not isinstance(case.get("label_rationale"), str) or not case["label_rationale"] or not isinstance(case.get("oracle_evidence_path"), str):
            raise ReportError("case rationale or oracle reference is invalid")
        suggestion = case.get("suggested_behavioral_check")
        if suggestion is not None and (not isinstance(suggestion, str) or not suggestion):
            raise ReportError("case suggested behavioral check is invalid")
        case_suites = case.get("suites")
        if not isinstance(case_suites, dict) or set(case_suites) != set(suite_ids):
            raise ReportError("case suite references conflict with suite definitions")
    if len(case_ids) != len(set(case_ids)):
        raise ReportError("duplicate results case ID")

    inputs = results["inputs"]
    if not isinstance(inputs, list) or not inputs:
        raise ReportError("results input inventory is invalid")
    allowed_kinds = {"manifest", "contract", "variant_source", "oracle_evidence", "suite"}
    for item in inputs:
        if not isinstance(item, dict) or item.get("kind") not in allowed_kinds or not isinstance(item.get("path"), str):
            raise ReportError("results input inventory row is invalid")
        if not isinstance(item.get("sha256"), str) or not _DIGEST_RE.fullmatch(item["sha256"]):
            raise ReportError("results input digest is invalid")
        if type(item.get("file_count")) is not int or item["file_count"] < 1 or type(item.get("bytes")) is not int or item["bytes"] < 0:
            raise ReportError("results input size facts are invalid")
    fingerprint = hashlib.sha256(
        "\n".join(
            f"{item['kind']}:{item.get('case_id', item.get('suite_id', ''))}:{item['sha256']}" for item in inputs
        ).encode("utf-8")
    ).hexdigest()
    if results["input_fingerprint"] != fingerprint:
        raise ReportError("input fingerprint conflicts with input inventory")
    _validate_case_snapshot(results, result_root)
    integrity = results["input_integrity"]
    if not isinstance(integrity, dict) or type(integrity.get("originals_unchanged")) is not bool:
        raise ReportError("input integrity fact is invalid")
    originals_unchanged = integrity["originals_unchanged"]

    expected_planned = len(cases) * len(suites) * repetitions
    if type(results["planned_runs"]) is not int or results["planned_runs"] != expected_planned:
        raise ReportError("planned run count conflicts with case, suite, or repetition inventory")
    recomputed_cases = []
    completed = 0
    for case in cases:
        suite_outcomes = {}
        for suite_id in suite_ids:
            suite_result = case["suites"][suite_id]
            if not isinstance(suite_result, dict) or not isinstance(suite_result.get("repetitions"), list):
                raise ReportError("case repetition records are missing")
            runs = suite_result["repetitions"]
            if len(runs) != repetitions:
                raise ReportError("run cardinality conflicts with frozen repetition count")
            recomputed_runs = []
            for index, run in enumerate(runs, 1):
                if not isinstance(run, dict) or run.get("case_id") != case["case_id"] or run.get("suite_id") != suite_id or run.get("repetition") != index:
                    raise ReportError("run identity or repetition order conflicts with its case/suite")
                decision, reason_codes = _recompute_run(
                    run,
                    suites_by_id[suite_id],
                    result_root,
                    originals_unchanged=originals_unchanged,
                )
                if run["decision"] != decision or sorted(run["reason_codes"]) != sorted(reason_codes):
                    raise ReportError("stored run decision conflicts with recomputed evidence")
                completed += int(run["exit_code"] is not None)
                recomputed_runs.append((decision, reason_codes))
            decisions = [item[0] for item in recomputed_runs]
            reasons = sorted({reason for _, codes in recomputed_runs for reason in codes})
            if not decisions or "INCONCLUSIVE" in decisions:
                observed = "INCONCLUSIVE"
            elif len(set(decisions)) > 1:
                observed = "INCONCLUSIVE"
                reasons = sorted(set(reasons + ["INCONSISTENT_REPETITIONS"]))
            else:
                observed = decisions[0]
            if suite_result.get("observed_decision") != observed or sorted(suite_result.get("reason_codes", [])) != reasons:
                raise ReportError("stored case/suite decision conflicts with run evidence")
            suite_outcomes[suite_id] = {"observed_decision": observed, "reason_codes": reasons, "repetitions": runs}
        recomputed_cases.append({**case, "suites": suite_outcomes})
    if type(results["completed_runs"]) is not int or results["completed_runs"] != completed:
        raise ReportError("completed run count conflicts with raw run facts")
    if results["suite_summaries"] != _aggregate_summaries(recomputed_cases, suite_ids):
        raise ReportError("suite aggregate conflicts with recomputed case decisions")
    if results["ab_comparison"] != _expected_transitions(recomputed_cases, suite_ids):
        raise ReportError("A/B transitions conflict with recomputed case decisions")
    expected_status = "PARTIAL" if not originals_unchanged or any(
        suite["observed_decision"] == "INCONCLUSIVE"
        for case in recomputed_cases for suite in case["suites"].values()
    ) else "COMPLETED"
    if results["audit_status"] != expected_status:
        raise ReportError("audit status conflicts with recomputed outcomes")
    if not isinstance(results["caveats"], list) or not all(isinstance(item, str) for item in results["caveats"]):
        raise ReportError("result caveats are invalid")


def _validate_case_snapshot(results: dict[str, Any], result_root: Path) -> None:
    binding = results.get("case_snapshot")
    if not isinstance(binding, dict) or set(binding) != {"path", "sha256", "snapshot_sha256"}:
        raise ReportError("case snapshot binding is invalid")
    if any(not isinstance(binding.get(key), str) or not _DIGEST_RE.fullmatch(binding[key]) for key in ("sha256", "snapshot_sha256")):
        raise ReportError("case snapshot digest is invalid")
    snapshot_path = _safe_ref(result_root, binding["path"])
    snapshot_bytes = snapshot_path.read_bytes()
    if hashlib.sha256(snapshot_bytes).hexdigest() != binding["sha256"]:
        raise ReportError("case snapshot file digest mismatch")
    document = _load_json(snapshot_path, "case identity snapshot")
    if set(document) != {"schema_version", "payload", "snapshot_sha256"} or document.get("schema_version") != "1":
        raise ReportError("case identity snapshot schema is invalid")
    payload = document.get("payload")
    snapshot_sha256 = document.get("snapshot_sha256")
    if not isinstance(payload, dict) or not isinstance(snapshot_sha256, str) or not _DIGEST_RE.fullmatch(snapshot_sha256):
        raise ReportError("case identity snapshot content is invalid")
    if hashlib.sha256(canonical_json(payload)).hexdigest() != snapshot_sha256:
        raise ReportError("case identity snapshot canonical digest mismatch")
    if binding["snapshot_sha256"] != snapshot_sha256:
        raise ReportError("case snapshot canonical digest binding mismatch")
    manifest_rows = [item for item in results["inputs"] if item.get("kind") == "manifest"]
    if len(manifest_rows) != 1 or payload.get("manifest_sha256") != manifest_rows[0]["sha256"]:
        raise ReportError("case snapshot manifest identity conflict")
    try:
        expected = snapshot_payload_from_results(results)
    except (KeyError, TypeError, ValueError) as exc:
        raise ReportError("case snapshot cannot be compared to result identity") from exc
    if payload != expected:
        raise ReportError("case snapshot does not match result identity")


def validate_result_evidence(results: dict[str, Any], result_root: Path) -> None:
    if pytest.__version__ != SUPPORTED_PYTEST_VERSION:
        raise ReportError(
            f"unsupported pytest version {pytest.__version__}; AcceptanceLens 0.1.2 requires pytest {SUPPORTED_PYTEST_VERSION}"
        )
    if not isinstance(results, dict):
        raise ReportError("results JSON root must be an object")
    if not result_root.is_dir() or result_root.is_symlink():
        raise ReportError("results directory must be a regular directory")
    _validate_result_schema(results, result_root)


def _evidence_link(ref: str | None, evidence_prefix: str = ".") -> str:
    if not ref:
        return "No file recorded"
    target = ref if evidence_prefix == "." else f"{evidence_prefix.rstrip('/')}/{ref}"
    escaped = html.escape(target, quote=True)
    return f'<a href="{escaped}">{html.escape(PurePosixPath(ref).name)}</a>'


def _correctness(expected: str, observed: str) -> tuple[str, str]:
    if observed == "INCONCLUSIVE":
        return "unresolved", "Unresolved"
    if expected == "VALID" and observed == "ACCEPT":
        return "correct", "Correct accept"
    if expected == "INVALID" and observed == "REJECT":
        return "correct", "Correct reject"
    if expected == "INVALID":
        return "mismatch", "False accept"
    return "mismatch", "False reject"


def _case_evidence_links(case: dict[str, Any], suite_ids: list[str], evidence_prefix: str = ".") -> str:
    links: list[str] = []
    for suite_id in suite_ids:
        for run in case["suites"][suite_id]["repetitions"]:
            evidence = run.get("evidence", {})
            for key in ("console_path", "junit_path", "pytest_run_path", "command_path"):
                if evidence.get(key):
                    links.append(_evidence_link(evidence[key], evidence_prefix))
    return " · ".join(links) if links else "No raw run files recorded"


def _finding_rows(results: dict[str, Any]) -> list[tuple[dict[str, Any], str, str, str]]:
    suite_ids = [suite["suite_id"] for suite in results["suite_definitions"]]
    findings = []
    for case in results["case_results"]:
        for suite_id in suite_ids:
            observed = case["suites"][suite_id]["observed_decision"]
            kind, label = _correctness(case["expected_label"], observed)
            if kind == "mismatch":
                findings.append((case, suite_id, observed, label))
    return findings


def _html_document(results: dict[str, Any], evidence_prefix: str = ".") -> str:
    suite_ids = [row["suite_id"] for row in results["suite_definitions"]]
    findings = _finding_rows(results)
    cards = []
    for summary in results["suite_summaries"]:
        cards.append(
            "<section class='suite-card'>"
            f"<h2>Suite {html.escape(summary['suite_id'])}</h2>"
            f"<p>{summary['planned_cases']} planned labeled cases; "
            f"{summary['assessed_valid']}/{summary['planned_valid']} valid and "
            f"{summary['assessed_invalid']}/{summary['planned_invalid']} invalid conclusively assessed.</p>"
            f"<p><strong>{summary['false_accepts']}</strong> false accepts · "
            f"<strong>{summary['false_rejects']}</strong> false rejects · "
            f"<strong>{summary['unresolved_valid'] + summary['unresolved_invalid']}</strong> unresolved.</p>"
            "</section>"
        )
    finding_cards = []
    for case, suite_id, observed, label in findings:
        evidence = _case_evidence_links(case, suite_ids, evidence_prefix)
        suggestion = case.get("suggested_behavioral_check") or "No suggested behavioral check was supplied."
        finding_cards.append(
            "<article class='finding mismatch'>"
            f"<div class='state mismatch'>{html.escape(label.upper())}</div>"
            f"<h3>{html.escape(case['case_id'])}</h3>"
            f"<p><strong>Expected label:</strong> {html.escape(case['expected_label'])} · "
            f"<strong>Observed verdict:</strong> {html.escape(suite_id)} returned {html.escape(observed)}.</p>"
            f"<p><strong>Requirement:</strong> {html.escape(', '.join(case['affected_requirement_ids']))}</p>"
            f"<p><strong>Label rationale:</strong> {html.escape(case['label_rationale'])}</p>"
            f"<p><strong>Human-authored suggested behavioral check:</strong> {html.escape(suggestion)}</p>"
            f"<p class='evidence'>{evidence}</p></article>"
        )
    case_cards = []
    for case in results["case_results"]:
        outcomes = []
        for suite_id in suite_ids:
            observed = case["suites"][suite_id]["observed_decision"]
            state, correctness = _correctness(case["expected_label"], observed)
            reasons = ", ".join(case["suites"][suite_id]["reason_codes"]) or "—"
            outcomes.append(
                "<div class='suite-outcome'>"
                f"<h4>{html.escape(suite_id)}</h4><span class='observed {html.escape(observed.lower())}'>"
                f"Observed {html.escape(observed)}</span><span class='state {state}'>{html.escape(correctness)}</span>"
                f"<p class='reason'>{html.escape(reasons)}</p></div>"
            )
        suggestion = case.get("suggested_behavioral_check") or "No suggested behavioral check was supplied."
        case_cards.append(
            "<article class='case-card'>"
            f"<div class='case-heading'><h3>{html.escape(case['case_id'])}</h3>"
            f"<span class='label'>{html.escape(case['expected_label'])}</span></div>"
            f"<div class='outcomes'>{''.join(outcomes)}</div>"
            f"<p><strong>Requirements:</strong> {html.escape(', '.join(case['affected_requirement_ids']))}</p>"
            f"<p><strong>Independent label rationale:</strong> {html.escape(case['label_rationale'])}</p>"
            f"<p><strong>Suggested behavioral check:</strong> {html.escape(suggestion)}</p>"
            f"<p class='evidence'>{_case_evidence_links(case, suite_ids, evidence_prefix)}</p></article>"
        )
    requirement_cards = []
    for requirement in results["requirements"]:
        challenge_rows = []
        for case in results["case_results"]:
            if requirement["id"] not in case["affected_requirement_ids"]:
                continue
            suite_bits = []
            for suite_id in suite_ids:
                observed = case["suites"][suite_id]["observed_decision"]
                state, label = _correctness(case["expected_label"], observed)
                suite_bits.append(f"{html.escape(suite_id)}: {html.escape(observed)} ({html.escape(label)})")
            challenge_rows.append(
                f"<li><strong>{html.escape(case['case_id'])}</strong> — {html.escape(case['expected_label'])}; "
                f"{' · '.join(suite_bits)}</li>"
            )
        requirement_cards.append(
            "<article class='requirement-card'>"
            f"<h3>{html.escape(requirement['id'])}</h3><p>{html.escape(requirement['text'])}</p>"
            f"<ul>{''.join(challenge_rows) or '<li>No labeled challenge recorded.</li>'}</ul></article>"
        )
    transition_cards = []
    if results["ab_comparison"]["comparable"]:
        for item in results["ab_comparison"]["transitions"]:
            transition_cards.append(
                "<article class='transition-card'>"
                f"<strong>{html.escape(item['case_id'])}</strong> · {html.escape(item['expected_label'])}"
                f"<p>{html.escape(item['suite_a'])}: {html.escape(item['suite_a_decision'])} → "
                f"{html.escape(item['suite_b'])}: {html.escape(item['suite_b_decision'])}</p></article>"
            )
    suite_notes = "".join(
        f"<li><strong>{html.escape(item['suite_id'])}:</strong> {html.escape(item.get('reviewer_note') or 'No reviewer note supplied.')}</li>"
        for item in results["suite_definitions"]
    )
    caveats = "".join(f"<li>{html.escape(item)}</li>" for item in results["caveats"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(results['task_name'])} — AcceptanceLens audit</title>
<style>
:root {{ color-scheme: light; --ink:#142238; --muted:#4b5c72; --line:#d7e0ea; --paper:#fff; --bg:#f1f5f9; --navy:#13233c; --teal:#075d56; --red:#9f2938; --amber:#805b00; }}
* {{ box-sizing:border-box }} body {{ margin:0; background:var(--bg); color:var(--ink); font:16px/1.5 system-ui,-apple-system,Segoe UI,sans-serif }}
main {{ max-width:1100px; margin:0 auto; padding:24px 18px 56px }} header {{ background:var(--navy); color:#fff; padding:26px; border-radius:18px }}
h1 {{ margin:0; font-size:clamp(1.7rem,4vw,2.4rem); line-height:1.15 }} h2 {{ margin:28px 0 12px }} h3 {{ margin:6px 0 8px }} h4 {{ margin:0 0 8px }} p {{ margin:.45rem 0 }}
.eyebrow {{ color:#9be4dc; font-weight:750; letter-spacing:.08em; text-transform:uppercase; font-size:.78rem }} .muted {{ color:#dce7f3 }}
.cards,.finding-list,.case-list,.requirements,.transitions {{ display:grid; gap:12px; margin:14px 0 }} .cards {{ grid-template-columns:repeat(auto-fit,minmax(230px,1fr)) }}
.finding-list {{ grid-template-columns:repeat(auto-fit,minmax(280px,1fr)) }} .case-list {{ grid-template-columns:repeat(auto-fit,minmax(290px,1fr)) }}
.suite-card,.finding,.case-card,.requirement-card,.transition-card,.notice {{ background:var(--paper); border:1px solid var(--line); border-radius:14px; padding:16px }}
.finding {{ border-left:5px solid var(--red) }} .state,.observed,.label {{ display:inline-block; border-radius:999px; padding:2px 9px; margin:3px 6px 3px 0; border:1px solid currentColor; font-weight:750; font-size:.83rem }}
.state.correct {{ color:var(--teal); background:#e8f6f3 }} .state.mismatch {{ color:var(--red); background:#fcecee }} .state.unresolved {{ color:var(--amber); background:#fff6dc }}
.observed.accept {{ color:var(--teal); background:#e8f6f3 }} .observed.reject {{ color:#344963; background:#edf2f7 }} .observed.inconclusive {{ color:var(--amber); background:#fff6dc }}
.case-heading {{ display:flex; align-items:center; justify-content:space-between; gap:8px }} .label {{ color:#2b3c53; background:#eef2f6 }}
.outcomes {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(145px,1fr)); gap:8px; margin:12px 0 }} .suite-outcome {{ background:#f7f9fc; border:1px solid var(--line); border-radius:10px; padding:10px }}
.reason,.evidence {{ color:var(--muted); font-size:.86rem; overflow-wrap:anywhere }} a {{ color:#124f91; text-decoration-thickness:1px; text-underline-offset:2px }}
.notice {{ border-left:5px solid #a47708; background:#fff8e6 }} .transition-card p {{ margin-bottom:0 }}
@media(max-width:600px) {{ main {{ padding:12px 10px 36px }} header {{ padding:19px 16px; border-radius:12px }} .cards,.finding-list,.case-list,.requirements,.transitions {{ grid-template-columns:1fr }} .outcomes {{ grid-template-columns:1fr }} .case-card,.finding,.requirement-card {{ padding:13px }} }}
</style></head><body><main>
<header><div class="eyebrow">AcceptanceLens · local acceptance-suite audit</div><h1>{html.escape(results['task_name'])}</h1>
<p>Task: {html.escape(results['task_id'])} · Audit: {html.escape(results['audit_id'])} · run status: <strong>{html.escape(results['audit_status'])}</strong></p>
<p class="muted">{len(results['case_results'])} planned labeled cases · {results['completed_runs']}/{results['planned_runs']} subprocess runs completed · input fingerprint {html.escape(results['input_fingerprint'][:16])}</p></header>
<div class="cards">{''.join(cards)}</div>
<p class="notice">Expected labels and rationales are reviewer-supplied. The observed pytest decision is shown separately from its correctness against those labels. This report does not prove the labels or generalize beyond these cases.</p>
<h2>Evidence-backed counterexamples</h2><p>Each finding links to raw run evidence. Suggested checks are human-authored and are not generated fixes.</p>
<div class="finding-list">{''.join(finding_cards) or '<p>No false accept or false reject was observed in this run.</p>'}</div>
<h2>Case-by-case results</h2><div class="case-list">{''.join(case_cards)}</div>
<h2>Requirement-to-challenge matrix</h2><p>These are the specific labeled challenges attempted; this is not exhaustive requirement coverage.</p>
<div class="requirements">{''.join(requirement_cards)}</div>
{('<h2>Suite A to B transitions</h2><div class="transitions">' + ''.join(transition_cards) + '</div>') if transition_cards else ''}
<h2>Suite notes</h2><ul>{suite_notes}</ul><h2>Limits</h2><ul>{caveats}</ul>
<p class="reason">Environment: Python {html.escape(results['environment']['python'])}, pytest {html.escape(results['environment']['pytest'])}, {html.escape(results['environment']['os'])} {html.escape(results['environment']['os_release'])} ({html.escape(results['environment']['architecture'])}). Run ID {html.escape(results['run_id'])}.</p>
</main></body></html>"""


def _markdown_document(results: dict[str, Any], evidence_prefix: str = ".") -> str:
    suite_ids = [suite["suite_id"] for suite in results["suite_definitions"]]
    lines = [
        f"# {results['task_name']} — AcceptanceLens audit",
        "",
        f"- Audit: `{results['audit_id']}`; task: `{results['task_id']}`; run status: **{results['audit_status']}**.",
        f"- Planned labeled cases: {len(results['case_results'])}; completed subprocess runs: {results['completed_runs']}/{results['planned_runs']}.",
        f"- Frozen input fingerprint: `{results['input_fingerprint']}`; originals unchanged: `{str(results['input_integrity']['originals_unchanged']).lower()}`.",
        "",
        "Expected labels are reviewer-supplied. The observed pytest decision is shown separately from correctness against those labels.",
        "",
        "## Suite summaries",
        "",
        "| Suite | Planned valid / invalid | Assessed valid / invalid | False accepts | False rejects | Unresolved valid / invalid |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    summary_by_id = {row["suite_id"]: row for row in results["suite_summaries"]}
    for suite_id in suite_ids:
        row = summary_by_id[suite_id]
        lines.append(
            f"| `{suite_id}` | {row['planned_valid']} / {row['planned_invalid']} | {row['assessed_valid']} / {row['assessed_invalid']} | "
            f"{row['false_accepts']} | {row['false_rejects']} | {row['unresolved_valid']} / {row['unresolved_invalid']} |"
        )
    lines += ["", "## Evidence-backed counterexamples", ""]
    findings = _finding_rows(results)
    if findings:
        for case, suite_id, observed, label in findings:
            lines += [
                f"### {label}: `{case['case_id']}`",
                "",
                f"- Expected label: **{case['expected_label']}**; observed decision: **{suite_id} = {observed}**.",
                f"- Requirement: `{', '.join(case['affected_requirement_ids'])}`.",
                f"- Label rationale: {case['label_rationale']}",
                f"- Human-authored suggested behavioral check: {case.get('suggested_behavioral_check') or 'No suggestion supplied.'}",
                f"- Raw evidence: {_case_evidence_links(case, suite_ids, evidence_prefix)}",
                "",
            ]
    else:
        lines.append("No false accept or false reject was observed in this run.\n")
    lines += ["## Case-by-case results", ""]
    for case in results["case_results"]:
        lines += [f"### `{case['case_id']}` — expected {case['expected_label']}", "", case["label_rationale"], ""]
        for suite_id in suite_ids:
            observed = case["suites"][suite_id]["observed_decision"]
            _, correctness = _correctness(case["expected_label"], observed)
            lines.append(f"- **{suite_id}:** observed `{observed}`; **{correctness}**. Reasons: {', '.join(case['suites'][suite_id]['reason_codes']) or 'none'}.")
        lines.append(f"- Requirements: `{', '.join(case['affected_requirement_ids'])}`.")
        lines.append(f"- Suggested behavioral check: {case.get('suggested_behavioral_check') or 'No suggestion supplied.'}")
        lines.append(f"- Evidence: {_case_evidence_links(case, suite_ids, evidence_prefix)}")
        lines.append("")
    lines += ["## Requirement-to-challenge matrix", "", "Specific labeled challenges attempted; this list is not exhaustive requirement coverage.", ""]
    for requirement in results["requirements"]:
        lines += [f"### `{requirement['id']}`", "", requirement["text"], ""]
        for case in results["case_results"]:
            if requirement["id"] in case["affected_requirement_ids"]:
                outcomes = "; ".join(
                    f"{suite_id}: {case['suites'][suite_id]['observed_decision']} ({_correctness(case['expected_label'], case['suites'][suite_id]['observed_decision'])[1]})"
                    for suite_id in suite_ids
                )
                lines.append(f"- `{case['case_id']}` ({case['expected_label']}): {outcomes}.")
        lines.append("")
    if results["ab_comparison"]["comparable"]:
        lines += ["## Suite A to B transitions", ""]
        for row in results["ab_comparison"]["transitions"]:
            lines.append(f"- `{row['case_id']}` ({row['expected_label']}): {row['suite_a']} `{row['suite_a_decision']}` → {row['suite_b']} `{row['suite_b_decision']}`.")
    lines += ["", "## Caveats", ""]
    lines.extend(f"- {item}" for item in results["caveats"])
    lines += ["", f"Environment: Python {results['environment']['python']}, pytest {results['environment']['pytest']}, {results['environment']['os']} {results['environment']['os_release']} ({results['environment']['architecture']}). Run ID `{results['run_id']}`.", ""]
    return "\n".join(lines)


def _relative_evidence_prefix(result_root: Path, report_parent: Path) -> str:
    try:
        relative = os.path.relpath(result_root.resolve(strict=True), report_parent.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise ReportError("report output must share a filesystem from which evidence can be linked") from exc
    return Path(relative).as_posix()


def write_reports(results: dict[str, Any], result_root: Path, html_path: Path, markdown_path: Path) -> tuple[Path, Path]:
    validate_result_evidence(results, result_root)
    if html_path.exists() or html_path.is_symlink() or markdown_path.exists() or markdown_path.is_symlink():
        raise ReportError("refusing to overwrite an existing report")
    html_prefix = _relative_evidence_prefix(result_root, html_path.parent)
    markdown_prefix = _relative_evidence_prefix(result_root, markdown_path.parent)
    html_path.write_text(_html_document(results, html_prefix), encoding="utf-8")
    markdown_path.write_text(_markdown_document(results, markdown_prefix), encoding="utf-8")
    return html_path, markdown_path


def report_from_json(results_path: str | Path, html_path: str | Path) -> tuple[Path, Path]:
    source = Path(results_path).resolve(strict=True)
    results = _load_json(source, "results JSON")
    html_target = Path(html_path).absolute()
    if html_target.suffix.lower() != ".html":
        raise ReportError("report output path must end in .html")
    md_target = html_target.with_suffix(".md")
    if html_target.resolve(strict=False) == source or md_target.resolve(strict=False) == source:
        raise ReportError("report output cannot overwrite results.json")
    return write_reports(results, source.parent, html_target, md_target)
