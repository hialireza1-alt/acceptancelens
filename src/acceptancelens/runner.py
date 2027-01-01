"""Reviewed-local pytest execution and evidence collection."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from . import __version__
from .classify import (
    RECORDER_SCHEMA_VERSION,
    SUPPORTED_PYTEST_VERSION,
    EvidenceError,
    classify_run,
    parse_junit,
    recorder_run_summary,
    sha256_bytes,
)
from .manifest import LoadedManifest, _inventory, _tree_digest, load_manifest, verify_inputs_unchanged
from .snapshot import snapshot_document, snapshot_payload_from_loaded


class AuditError(ValueError):
    """Audit cannot safely start or complete under the requested policy."""


def validate_pytest_runtime() -> None:
    actual_version = getattr(pytest, "__version__", "unknown")
    if actual_version != SUPPORTED_PYTEST_VERSION:
        raise AuditError(
            f"unsupported pytest version {actual_version}; AcceptanceLens 0.1.2 requires pytest {SUPPORTED_PYTEST_VERSION}"
        )
    expected_codes = {
        "OK": 0,
        "TESTS_FAILED": 1,
        "INTERRUPTED": 2,
        "INTERNAL_ERROR": 3,
        "USAGE_ERROR": 4,
        "NO_TESTS_COLLECTED": 5,
        "MAX_WARNINGS_ERROR": 6,
    }
    actual_codes = {name: int(code) for name, code in pytest.ExitCode.__members__.items()}
    if actual_codes != expected_codes:
        raise AuditError("pytest 9.2.0 exit-code API does not match the locked AcceptanceLens policy")


def _sha256_path(path: Path) -> str | None:
    try:
        return sha256_bytes(path.read_bytes()) if path.is_file() else None
    except OSError:
        return None


def _safe_output_path(path: str | Path, input_base: Path) -> Path:
    target = Path(path).absolute()
    if target.exists() or target.is_symlink():
        raise AuditError("output path already exists; refusing to overwrite evidence")
    parent = target.parent.resolve(strict=True)
    target = parent / target.name
    if target == input_base or target.is_relative_to(input_base):
        raise AuditError("output directory must be outside the manifest input directory")
    if input_base.is_relative_to(target):
        raise AuditError("output directory cannot be an ancestor of the manifest input directory")
    if not target.name or target.name in {".", ".."}:
        raise AuditError("invalid output directory")
    return target


def _stage_tree(source: Path, destination: Path) -> None:
    shutil.copytree(source, destination, symlinks=False)


def _minimal_env(
    workspace: Path,
    source_dir: Path,
    recorder_path: Path,
    identity: dict[str, Any],
) -> dict[str, str]:
    home = workspace / "home"
    temp = workspace / "tmp"
    home.mkdir(exist_ok=True)
    temp.mkdir(exist_ok=True)
    env = {
        "PATH": str(Path(sys.executable).parent),
        "HOME": str(home),
        "TMPDIR": str(temp),
        "TEMP": str(temp),
        "TMP": str(temp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONPATH": os.pathsep.join((str(source_dir), str(Path(__file__).resolve().parents[1]))),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "ACCEPTANCELENS_RECORDER_PATH": str(recorder_path),
        "ACCEPTANCELENS_RUN_IDENTITY": json.dumps(identity, sort_keys=True),
    }
    if os.name == "nt" and os.environ.get("SystemRoot"):
        env["SystemRoot"] = os.environ["SystemRoot"]
    return env


def _process_group_exists(process_id: int) -> bool:
    if os.name != "posix":
        return False
    try:
        os.killpg(process_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _cleanup_process_group(process: subprocess.Popen[bytes]) -> tuple[bool, str, bool]:
    """Best-effort bounded cleanup; this is mistake containment, not a sandbox."""
    signal_used = "none"
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGTERM)
            signal_used = "SIGTERM"
        except ProcessLookupError:
            return True, signal_used, False
        except OSError:
            return False, signal_used, True
    else:
        try:
            process.terminate()
            signal_used = "terminate"
        except OSError:
            pass
    try:
        process.wait(timeout=0.15)
    except subprocess.TimeoutExpired:
        pass
    exists = _process_group_exists(process.pid) if os.name == "posix" else process.poll() is None
    if exists:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
                signal_used = "SIGKILL"
            else:
                process.kill()
                signal_used = "kill"
        except (ProcessLookupError, OSError):
            pass
    if process.poll() is None:
        try:
            process.wait(timeout=0.15)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=0.15)
            except subprocess.TimeoutExpired:
                return False, signal_used, True
    if os.name != "posix":
        return process.poll() is not None, signal_used, True
    confirmation_deadline = time.monotonic() + 0.2
    while _process_group_exists(process.pid) and time.monotonic() < confirmation_deadline:
        time.sleep(0.02)
    return not _process_group_exists(process.pid), signal_used, True


def _run_bounded(
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout_seconds: float,
    log_path: Path,
) -> dict[str, Any]:
    started = time.monotonic()
    timed_out = False
    cleanup_confirmed: bool | None = None
    cleanup_attempted = False
    cleanup_signal = "none"
    process_group_check_supported = os.name == "posix"
    process_group_checked_after_leader_exit = False
    surviving_process_group_detected = False
    pipe_drain_expired = False
    truncated = False
    stored = 0
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("wb") as log_stream:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            shell=False,
            start_new_session=(os.name == "posix"),
        )
        assert process.stdout is not None
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        deadline = started + timeout_seconds
        drain_deadline: float | None = None
        while True:
            now = time.monotonic()
            if not timed_out and now >= deadline:
                timed_out = True
                if process.poll() is not None and process_group_check_supported:
                    process_group_checked_after_leader_exit = True
                    surviving_process_group_detected = _process_group_exists(process.pid)
                cleanup_attempted = True
                cleanup_confirmed, cleanup_signal, _ = _cleanup_process_group(process)
                drain_deadline = time.monotonic() + 0.25
            if not timed_out and process.poll() is not None and not selector.get_map():
                if process_group_check_supported:
                    process_group_checked_after_leader_exit = True
                    surviving_process_group_detected = _process_group_exists(process.pid)
                    if surviving_process_group_detected:
                        cleanup_attempted = True
                        cleanup_confirmed, cleanup_signal, _ = _cleanup_process_group(process)
                break
            if timed_out and drain_deadline is not None and now >= drain_deadline:
                if selector.get_map():
                    pipe_drain_expired = True
                    for key in list(selector.get_map().values()):
                        try:
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                        except (KeyError, OSError, ValueError):
                            pass
                break
            if not selector.get_map():
                leader_code = process.poll()
                if leader_code is None and not timed_out:
                    try:
                        process.wait(timeout=max(0.01, min(deadline - now, 0.1)))
                    except subprocess.TimeoutExpired:
                        continue
                elif leader_code is not None and not timed_out:
                    if process_group_check_supported and not process_group_checked_after_leader_exit:
                        process_group_checked_after_leader_exit = True
                        surviving_process_group_detected = _process_group_exists(process.pid)
                        if surviving_process_group_detected:
                            cleanup_attempted = True
                            cleanup_confirmed, cleanup_signal, _ = _cleanup_process_group(process)
                    break
                continue
            active_deadline = drain_deadline if timed_out else deadline
            remaining = (active_deadline or now) - time.monotonic()
            events = selector.select(timeout=max(0.01, min(remaining, 0.1)))
            for key, _ in events:
                try:
                    chunk = os.read(key.fd, 8192)
                except OSError:
                    chunk = b""
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                available = max(0, 256_000 - stored)
                if available:
                    kept = chunk[:available]
                    log_stream.write(kept)
                    stored += len(kept)
                if len(chunk) > available:
                    truncated = True
        selector.close()
        try:
            process.stdout.close()
        except OSError:
            pass
        if process.poll() is None:
            cleanup_attempted = True
            cleanup_confirmed, cleanup_signal, _ = _cleanup_process_group(process)
        try:
            return_code = process.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
            try:
                return_code = process.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                return_code = None
                cleanup_confirmed = False
    return {
        "exit_code": return_code,
        "timed_out": timed_out,
        "log_truncated": truncated,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "log_bytes": stored,
        "leader_exited": return_code is not None,
        "cleanup_attempted": cleanup_attempted,
        "cleanup_confirmed": cleanup_confirmed,
        "cleanup_signal": cleanup_signal,
        "pipe_drain_expired": pipe_drain_expired,
        "process_group_check_supported": process_group_check_supported,
        "process_group_checked_after_leader_exit": process_group_checked_after_leader_exit,
        "surviving_process_group_detected": surviving_process_group_detected,
    }


def _stage_digest(path: Path) -> str:
    entries = _inventory(path, "staged workspace")
    return _tree_digest(path, entries)


def _run_one(
    variant: dict[str, Any],
    suite: dict[str, Any],
    repetition: int,
    output: Path,
    timeout_seconds: float,
) -> dict[str, Any]:
    run_dir_name = f"{variant['case_id']}__{suite['suite_id']}__r{repetition:02d}"
    run_evidence = output / "evidence" / run_dir_name
    run_evidence.mkdir(parents=True, exist_ok=False)
    raw_log_path = run_evidence / "console.raw.txt"
    log_path = run_evidence / "console.txt"
    junit_path = run_evidence / "junit.xml"
    command_path = run_evidence / "command.json"
    recorder_path = run_evidence / "pytest-run.json"
    identity = {
        "case_id": variant["case_id"],
        "suite_id": suite["suite_id"],
        "repetition": repetition,
    }
    base_row: dict[str, Any] = {
        "case_id": variant["case_id"],
        "suite_id": suite["suite_id"],
        "repetition": repetition,
        "decision": "INCONCLUSIVE",
        "reason_codes": [],
        "exit_code": None,
        "timed_out": False,
        "log_truncated": False,
        "leader_exited": False,
        "cleanup_attempted": False,
        "cleanup_confirmed": None,
        "cleanup_signal": "none",
        "pipe_drain_expired": False,
        "process_group_check_supported": os.name == "posix",
        "process_group_checked_after_leader_exit": False,
        "surviving_process_group_detected": False,
        "elapsed_seconds": 0.0,
        "run_timeout_seconds": timeout_seconds,
        "staged_inputs_unchanged": None,
        "test_summary": None,
        "recorder_summary": None,
        "evidence": {},
    }
    work: Path | None = None
    try:
        work = Path(tempfile.mkdtemp(prefix="acceptancelens-"))
        source_copy = work / "candidate"
        tests_copy = work / "tests"
        _stage_tree(variant["source_path"], source_copy)
        _stage_tree(suite["test_path"], tests_copy)
        before_digest = hashlib.sha256(
            (_stage_digest(source_copy) + _stage_digest(tests_copy)).encode("ascii")
        ).hexdigest()
        config_rel = suite["config_path"].relative_to(suite["test_path"])
        config_copy = tests_copy / config_rel
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-p",
            "acceptancelens.pytest_recorder",
            "-o",
            "xfail_strict=true",
            "--junitxml",
            str(junit_path),
            "-c",
            str(config_copy),
            str(tests_copy),
        ]
        command_evidence = {
                    "argv": command,
                    "cwd": str(work),
                    "output_root": str(output),
                    "junit_path": str(junit_path),
                    "pytest_run_path": str(recorder_path),
                    "identity": identity,
                    "timeout_seconds": timeout_seconds,
                    "expected_test_ids": suite["required_test_ids"],
                    "allow_additional_tests": suite["allow_additional_tests"],
                }
        command_path.write_text(json.dumps(command_evidence, indent=2) + "\n", encoding="utf-8")
        outcome = _run_bounded(
            command,
            work,
            _minimal_env(work, source_copy, recorder_path, identity),
            timeout_seconds,
            raw_log_path,
        )
        base_row.update(outcome)
        command_evidence["process_outcome"] = {
            key: outcome[key]
            for key in (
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
        }
        command_path.write_text(json.dumps(command_evidence, indent=2) + "\n", encoding="utf-8")
        raw_log = raw_log_path.read_bytes() if raw_log_path.is_file() else b""
        sanitized_log = raw_log.replace(str(work).encode("utf-8"), b"<isolated-workspace>")
        sanitized_log = sanitized_log.replace(str(output).encode("utf-8"), b"<audit-output>")
        log_path.write_bytes(sanitized_log)
        after_digest = hashlib.sha256(
            (_stage_digest(source_copy) + _stage_digest(tests_copy)).encode("ascii")
        ).hexdigest()
        base_row["staged_inputs_unchanged"] = before_digest == after_digest
        if before_digest != after_digest:
            base_row["decision"] = "INCONCLUSIVE"
            base_row["reason_codes"] = ["STAGED_INPUTS_MUTATED"]
        elif outcome["timed_out"]:
            base_row["decision"] = "INCONCLUSIVE"
            base_row["reason_codes"] = [
                "TIMEOUT",
                *( ["DESCENDANT_REMAINS_AFTER_LEADER_EXIT"] if outcome["surviving_process_group_detected"] else []),
                *([] if outcome["cleanup_confirmed"] is True else ["CLEANUP_UNCERTAIN"]),
                *(["PIPE_DRAIN_DEADLINE_REACHED"] if outcome["pipe_drain_expired"] else []),
            ]
        elif outcome["surviving_process_group_detected"]:
            base_row["decision"] = "INCONCLUSIVE"
            base_row["reason_codes"] = [
                "DESCENDANT_REMAINS_AFTER_LEADER_EXIT",
                *([] if outcome["cleanup_confirmed"] is True else ["CLEANUP_UNCERTAIN"]),
            ]
        elif outcome["exit_code"] is not None and not outcome["process_group_check_supported"]:
            base_row["decision"] = "INCONCLUSIVE"
            base_row["reason_codes"] = ["PROCESS_GROUP_CHECK_UNSUPPORTED"]
        elif outcome["exit_code"] is not None and not outcome["process_group_checked_after_leader_exit"]:
            base_row["decision"] = "INCONCLUSIVE"
            base_row["reason_codes"] = ["PROCESS_GROUP_CHECK_NOT_COMPLETED"]
        elif outcome["log_truncated"]:
            base_row["decision"] = "INCONCLUSIVE"
            base_row["reason_codes"] = ["LOG_TRUNCATED"]
        else:
            try:
                summary = parse_junit(junit_path)
                base_row["test_summary"] = summary.as_json()
                recorder_data = json.loads(recorder_path.read_text(encoding="utf-8"))
                if not isinstance(recorder_data, dict):
                    raise EvidenceError("RECORDER_ROOT_INVALID")
                base_row["recorder_summary"] = recorder_run_summary(recorder_data)
                decision, reasons = classify_run(
                    outcome["exit_code"],
                    summary,
                    suite["required_test_ids"],
                    suite["allow_additional_tests"],
                    recorder_data,
                )
                base_row["decision"] = decision
                base_row["reason_codes"] = reasons
            except EvidenceError as exc:
                base_row["decision"] = "INCONCLUSIVE"
                base_row["reason_codes"] = [str(exc)]
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                base_row["decision"] = "INCONCLUSIVE"
                base_row["reason_codes"] = ["RECORDER_MISSING_OR_INVALID", type(exc).__name__]
        base_row["evidence"] = {
            "console_path": log_path.relative_to(output).as_posix(),
            "console_sha256": _sha256_path(log_path),
            "raw_console_path": raw_log_path.relative_to(output).as_posix(),
            "raw_console_sha256": _sha256_path(raw_log_path),
            "command_path": command_path.relative_to(output).as_posix(),
            "command_sha256": _sha256_path(command_path),
            "pytest_run_path": recorder_path.relative_to(output).as_posix() if recorder_path.exists() else None,
            "pytest_run_sha256": _sha256_path(recorder_path),
            "junit_path": junit_path.relative_to(output).as_posix() if junit_path.exists() else None,
            "junit_sha256": _sha256_path(junit_path),
        }
    except (OSError, shutil.Error, ValueError) as exc:
        base_row["decision"] = "INCONCLUSIVE"
        base_row["reason_codes"] = ["RUNNER_ERROR"]
        (run_evidence / "runner-error.txt").write_text(str(exc)[:2000], encoding="utf-8")
        base_row["evidence"] = {
            "console_path": log_path.relative_to(output).as_posix() if log_path.exists() else None,
            "console_sha256": _sha256_path(log_path),
            "raw_console_path": raw_log_path.relative_to(output).as_posix() if raw_log_path.exists() else None,
            "raw_console_sha256": _sha256_path(raw_log_path),
            "command_path": command_path.relative_to(output).as_posix() if command_path.exists() else None,
            "command_sha256": _sha256_path(command_path),
            "pytest_run_path": recorder_path.relative_to(output).as_posix() if recorder_path.exists() else None,
            "pytest_run_sha256": _sha256_path(recorder_path),
            "junit_path": junit_path.relative_to(output).as_posix() if junit_path.exists() else None,
            "junit_sha256": _sha256_path(junit_path),
            "runner_error_path": (run_evidence / "runner-error.txt").relative_to(output).as_posix(),
        }
    finally:
        if work is not None and work.exists():
            try:
                shutil.rmtree(work)
            except OSError:
                base_row["decision"] = "INCONCLUSIVE"
                base_row["reason_codes"] = ["CLEANUP_UNCERTAIN"]
    base_row["evidence"] = {
        **base_row.get("evidence", {}),
        "console_sha256": _sha256_path(log_path),
        "raw_console_sha256": _sha256_path(raw_log_path),
        "command_sha256": _sha256_path(command_path),
        "pytest_run_sha256": _sha256_path(recorder_path),
        "junit_sha256": _sha256_path(junit_path),
        "runner_error_sha256": _sha256_path(run_evidence / "runner-error.txt"),
    }
    return base_row


def _aggregate(loaded: LoadedManifest, run_rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    by_case_suite: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in run_rows:
        by_case_suite.setdefault((row["case_id"], row["suite_id"]), []).append(row)
    case_rows: list[dict[str, Any]] = []
    for variant in loaded.variants:
        case_row: dict[str, Any] = {
            "case_id": variant["case_id"],
            "expected_label": variant["expected_label"],
            "affected_requirement_ids": variant["affected_requirement_ids"],
            "label_rationale": variant["label_rationale"],
            "suggested_behavioral_check": variant.get("suggested_behavioral_check"),
            "oracle_evidence_path": variant["oracle_evidence_path"],
            "suites": {},
        }
        for suite in loaded.suites:
            repetitions = by_case_suite.get((variant["case_id"], suite["suite_id"]), [])
            decisions = [row["decision"] for row in repetitions]
            reasons = sorted({reason for row in repetitions for reason in row["reason_codes"]})
            if not decisions or "INCONCLUSIVE" in decisions:
                observed = "INCONCLUSIVE"
            elif len(set(decisions)) > 1:
                observed = "INCONCLUSIVE"
                reasons = sorted(set(reasons + ["INCONSISTENT_REPETITIONS"]))
            else:
                observed = decisions[0]
            case_row["suites"][suite["suite_id"]] = {
                "observed_decision": observed,
                "reason_codes": reasons,
                "repetitions": repetitions,
            }
        case_rows.append(case_row)

    suite_summaries: list[dict[str, Any]] = []
    for suite in loaded.suites:
        rows = [row for row in case_rows]
        cells = {
            "valid_accept": 0,
            "valid_reject": 0,
            "valid_inconclusive": 0,
            "invalid_accept": 0,
            "invalid_reject": 0,
            "invalid_inconclusive": 0,
        }
        false_rejects = false_accepts = unresolved_valid = unresolved_invalid = 0
        for case_row in rows:
            expected = case_row["expected_label"].lower()
            observed = case_row["suites"][suite["suite_id"]]["observed_decision"].lower()
            cell = f"{expected}_{observed}"
            cells[cell] += 1
            if expected == "valid":
                false_rejects += int(observed == "reject")
                unresolved_valid += int(observed == "inconclusive")
            else:
                false_accepts += int(observed == "accept")
                unresolved_invalid += int(observed == "inconclusive")
        planned_valid = sum(row["expected_label"] == "VALID" for row in rows)
        planned_invalid = sum(row["expected_label"] == "INVALID" for row in rows)
        assessed_valid = planned_valid - unresolved_valid
        assessed_invalid = planned_invalid - unresolved_invalid
        suite_summaries.append(
            {
                "suite_id": suite["suite_id"],
                "planned_cases": len(rows),
                "planned_valid": planned_valid,
                "planned_invalid": planned_invalid,
                "assessed_valid": assessed_valid,
                "assessed_invalid": assessed_invalid,
                "assessed_fraction_valid": (assessed_valid / planned_valid) if planned_valid else None,
                "assessed_fraction_invalid": (assessed_invalid / planned_invalid) if planned_invalid else None,
                "false_rejects": false_rejects,
                "false_reject_rate": (false_rejects / assessed_valid) if assessed_valid else None,
                "false_accepts": false_accepts,
                "false_accept_rate": (false_accepts / assessed_invalid) if assessed_invalid else None,
                "unresolved_valid": unresolved_valid,
                "unresolved_invalid": unresolved_invalid,
                "matrix": cells,
            }
        )
    return case_rows, suite_summaries


def _ab_transitions(case_rows: list[dict[str, Any]], suites: tuple[dict[str, Any], ...]) -> dict[str, Any]:
    if len(suites) != 2:
        return {"comparable": False, "reason": "A/B comparison requires exactly two suites", "transitions": []}
    left, right = suites
    transitions = []
    for row in case_rows:
        a = row["suites"][left["suite_id"]]["observed_decision"]
        b = row["suites"][right["suite_id"]]["observed_decision"]
        transitions.append(
            {
                "case_id": row["case_id"],
                "expected_label": row["expected_label"],
                "suite_a": left["suite_id"],
                "suite_a_decision": a,
                "suite_b": right["suite_id"],
                "suite_b_decision": b,
                "transition": f"{a} -> {b}",
            }
        )
    return {"comparable": True, "reason": "same frozen case manifest and runner policy", "transitions": transitions}


def run_audit(manifest_path: str | Path, output_path: str | Path, *, trusted_local: bool) -> dict[str, Any]:
    if not trusted_local:
        raise AuditError("execution requires explicit --trusted-local consent")
    validate_pytest_runtime()
    loaded = load_manifest(manifest_path)
    output = _safe_output_path(output_path, loaded.base)
    output.mkdir(parents=False, exist_ok=False)
    (output / "evidence").mkdir()
    snapshot_payload = snapshot_payload_from_loaded(loaded)
    snapshot_bytes, snapshot_sha256 = snapshot_document(snapshot_payload)
    snapshot_path = output / "case-snapshot.json"
    snapshot_path.write_bytes(snapshot_bytes)
    snapshot_binding = {
        "path": snapshot_path.name,
        "sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
        "snapshot_sha256": snapshot_sha256,
    }
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    start = time.monotonic()
    total_budget = loaded.data["limits"]["total_budget_seconds"]
    per_run_timeout = loaded.data["limits"]["per_run_timeout_seconds"]
    repetitions = loaded.data["limits"]["repetitions"]
    deadline = start + total_budget
    run_rows: list[dict[str, Any]] = []
    planned_runs = len(loaded.variants) * len(loaded.suites) * repetitions
    for variant in loaded.variants:
        for suite in loaded.suites:
            for repetition in range(1, repetitions + 1):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    run_rows.append(
                        {
                            "case_id": variant["case_id"],
                            "suite_id": suite["suite_id"],
                            "repetition": repetition,
                            "decision": "INCONCLUSIVE",
                            "reason_codes": ["TOTAL_BUDGET_EXHAUSTED"],
                            "exit_code": None,
                            "timed_out": False,
                            "log_truncated": False,
                            "leader_exited": False,
                            "cleanup_attempted": False,
                            "cleanup_confirmed": None,
                            "cleanup_signal": "none",
                            "pipe_drain_expired": False,
                            "elapsed_seconds": 0.0,
                            "run_timeout_seconds": None,
                            "staged_inputs_unchanged": None,
                            "test_summary": None,
                            "recorder_summary": None,
                            "evidence": {},
                        }
                    )
                    continue
                run_rows.append(
                    _run_one(
                        variant,
                        suite,
                        repetition,
                        output,
                        min(per_run_timeout, remaining),
                    )
                )
    originals_unchanged = verify_inputs_unchanged(loaded)
    if not originals_unchanged:
        for row in run_rows:
            row["decision"] = "INCONCLUSIVE"
            row["reason_codes"] = sorted(set(row["reason_codes"] + ["ORIGINAL_INPUTS_CHANGED"]))
    case_rows, suite_summaries = _aggregate(loaded, run_rows)
    results = {
        "schema_version": "0.3",
        "product_version": __version__,
        "run_id": uuid.uuid4().hex[:12],
        "started_at": started_at,
        "elapsed_seconds": round(time.monotonic() - start, 3),
        "environment": {
            "python": platform.python_version(),
            "pytest": pytest.__version__,
            "os": platform.system(),
            "os_release": platform.release(),
            "architecture": platform.machine(),
        },
        "pytest_policy": {
            "supported_version": SUPPORTED_PYTEST_VERSION,
            "recorder_schema_version": RECORDER_SCHEMA_VERSION,
            "decision_rule": "structured phase reports reconciled with JUnit XML and process exit code",
        },
        "audit_id": loaded.data["audit_id"],
        "task_id": loaded.data["task_id"],
        "task_name": loaded.data["task_name"],
        "contract_path": loaded.data["contract_path"],
        "requirements": loaded.data["requirements"],
        "suite_definitions": [
            {
                "suite_id": suite["suite_id"],
                "pytest_config_path": suite["pytest_config_path"],
                "required_test_ids": suite["required_test_ids"],
                "allow_additional_tests": suite["allow_additional_tests"],
                "reviewer_note": suite["reviewer_note"],
            }
            for suite in loaded.suites
        ],
        "inputs": list(loaded.inputs),
        "input_fingerprint": loaded.fingerprint,
        "input_integrity": {"originals_unchanged": originals_unchanged},
        "limits": loaded.data["limits"],
        "planned_runs": planned_runs,
        "completed_runs": sum(row["exit_code"] is not None for row in run_rows),
        "case_results": case_rows,
        "case_snapshot": snapshot_binding,
        "suite_summaries": suite_summaries,
        "ab_comparison": _ab_transitions(case_rows, loaded.suites),
        "audit_status": (
            "PARTIAL"
            if not originals_unchanged
            or any(row["decision"] == "INCONCLUSIVE" for row in run_rows)
            or any(
                suite_row["observed_decision"] == "INCONCLUSIVE"
                for case_row in case_rows
                for suite_row in case_row["suites"].values()
            )
            else "COMPLETED"
        ),
        "caveats": [
            "Expected labels and rationales are reviewer-supplied; this tool does not prove their truth.",
            "Reviewed source and tests execute with the caller's local account privileges; temporary folders are not a security sandbox.",
            "An ACCEPT or REJECT describes this observed run under the frozen suite and policy, not general solution quality.",
        ],
    }
    results_path = output / "results.json"
    results_path.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return results
