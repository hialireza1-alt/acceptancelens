from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def write_audit_inputs(
    parent: Path,
    test_source: str,
    *,
    required_test_ids: list[str] | None = None,
    timeout: int = 5,
    repetitions: int = 1,
    expected_label: str = "VALID",
) -> tuple[Path, Path]:
    parent.mkdir(parents=True, exist_ok=True)
    base = parent / "inputs"
    base.mkdir()
    source = base / "variants" / "case-1"
    source.mkdir(parents=True)
    (source / "solution.py").write_text("def value():\n    return 1\n", encoding="utf-8")
    oracle = base / "oracles" / "case-1.md"
    oracle.parent.mkdir()
    oracle.write_text("Label follows the exact test contract.\n", encoding="utf-8")
    tests = base / "suites" / "suite-1"
    tests.mkdir(parents=True)
    (tests / "pytest.ini").write_text("[pytest]\nxfail_strict = true\n", encoding="utf-8")
    (tests / "test_sample.py").write_text(test_source, encoding="utf-8")
    if required_test_ids is None:
        required_test_ids = ["test_sample::test_value"]
    spec = {
        "schema_version": "0.1",
        "audit_id": "test-audit",
        "task_id": "test-task",
        "task_name": "Test task",
        "contract_path": "contract.md",
        "requirements": [{"id": "REQ-1", "text": "Return the value 1."}],
        "variants": [
            {
                "case_id": "case-1",
                "source_dir": "variants/case-1",
                "expected_label": expected_label,
                "affected_requirement_ids": ["REQ-1"],
                "oracle_evidence_path": "oracles/case-1.md",
                "label_rationale": "The implementation follows the stated contract.",
            }
        ],
        "suites": [
            {
                "suite_id": "suite-1",
                "test_dir": "suites/suite-1",
                "pytest_config_path": "suites/suite-1/pytest.ini",
                "required_test_ids": required_test_ids,
                "allow_additional_tests": False,
                "reviewer_note": "Integration fixture.",
            }
        ],
        "limits": {
            "per_run_timeout_seconds": timeout,
            "total_budget_seconds": 30,
            "repetitions": repetitions,
        },
    }
    (base / "contract.md").write_text("Value must be 1.\n", encoding="utf-8")
    manifest = base / "manifest.json"
    manifest.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    return manifest, parent / "audit-output"


def minimal_results(task_name: str = "Demo task") -> dict[str, Any]:
    return {
        "schema_version": "0.1",
        "product_version": "0.1.0",
        "run_id": "abcd1234",
        "started_at": "2026-12-31T00:00:00+0000",
        "elapsed_seconds": 0.1,
        "environment": {"python": "3.12.16", "pytest": "9.2.0", "os": "Linux", "os_release": "test", "architecture": "x86_64"},
        "audit_id": "demo-audit",
        "task_id": "demo-task",
        "task_name": task_name,
        "contract_path": "contract.md",
        "requirements": [{"id": "REQ-1", "text": "Do <safe> behavior."}],
        "suite_definitions": [{"suite_id": "suite-a", "pytest_config_path": "tests/pytest.ini", "required_test_ids": ["test_sample::test_value"], "allow_additional_tests": False, "reviewer_note": "A note."}],
        "inputs": [],
        "input_fingerprint": "0" * 64,
        "input_integrity": {"originals_unchanged": True},
        "limits": {"per_run_timeout_seconds": 5, "total_budget_seconds": 30, "repetitions": 1},
        "planned_runs": 1,
        "completed_runs": 1,
        "case_results": [
            {
                "case_id": "case-1",
                "expected_label": "VALID",
                "affected_requirement_ids": ["REQ-1"],
                "label_rationale": "Valid rationale.",
                "oracle_evidence_path": "oracles/case-1.md",
                "suites": {"suite-a": {"observed_decision": "ACCEPT", "reason_codes": ["COMPLETE_SUCCESSFUL_RUN"], "repetitions": [{"evidence": {}}]}},
            }
        ],
        "suite_summaries": [{"suite_id": "suite-a", "planned_cases": 1, "planned_valid": 1, "planned_invalid": 0, "assessed_valid": 1, "assessed_invalid": 0, "assessed_fraction_valid": 1, "assessed_fraction_invalid": None, "false_rejects": 0, "false_reject_rate": 0, "false_accepts": 0, "false_accept_rate": None, "unresolved_valid": 0, "unresolved_invalid": 0, "matrix": {"valid_accept": 1, "valid_reject": 0, "valid_inconclusive": 0, "invalid_accept": 0, "invalid_reject": 0, "invalid_inconclusive": 0}}],
        "ab_comparison": {"comparable": False, "reason": "A/B comparison requires exactly two suites", "transitions": []},
        "audit_status": "COMPLETED",
        "caveats": ["Labels are reviewer-supplied."],
    }
