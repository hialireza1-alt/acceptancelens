"""Canonical case identity snapshots used to bind reports to reviewed inputs."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _case_identity(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": case["case_id"],
        "expected_label": case["expected_label"],
        "affected_requirement_ids": case["affected_requirement_ids"],
        "label_rationale": case["label_rationale"],
        "suggested_behavioral_check": case.get("suggested_behavioral_check"),
        "oracle_evidence_path": case["oracle_evidence_path"],
    }


def snapshot_payload_from_results(results: dict[str, Any]) -> dict[str, Any]:
    manifest_rows = [item for item in results["inputs"] if item.get("kind") == "manifest"]
    if len(manifest_rows) != 1:
        raise ValueError("snapshot requires exactly one manifest input row")
    return {
        "schema_version": "1",
        "manifest_sha256": manifest_rows[0]["sha256"],
        "input_fingerprint": results["input_fingerprint"],
        "audit_id": results["audit_id"],
        "task_id": results["task_id"],
        "task_name": results["task_name"],
        "contract_path": results["contract_path"],
        "requirements": results["requirements"],
        "suite_definitions": results["suite_definitions"],
        "cases": [_case_identity(case) for case in results["case_results"]],
        "inputs": results["inputs"],
        "limits": results["limits"],
    }


def snapshot_payload_from_loaded(loaded: Any) -> dict[str, Any]:
    manifest_rows = [item for item in loaded.inputs if item.get("kind") == "manifest"]
    if len(manifest_rows) != 1:
        raise ValueError("snapshot requires exactly one manifest input row")
    return {
        "schema_version": "1",
        "manifest_sha256": manifest_rows[0]["sha256"],
        "input_fingerprint": loaded.fingerprint,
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
        "cases": [_case_identity(variant) for variant in loaded.variants],
        "inputs": list(loaded.inputs),
        "limits": loaded.data["limits"],
    }


def snapshot_document(payload: dict[str, Any]) -> tuple[bytes, str]:
    snapshot_sha256 = hashlib.sha256(canonical_json(payload)).hexdigest()
    document = {"schema_version": "1", "payload": payload, "snapshot_sha256": snapshot_sha256}
    content = json.dumps(document, indent=2, ensure_ascii=False).encode("utf-8") + b"\n"
    return content, snapshot_sha256
