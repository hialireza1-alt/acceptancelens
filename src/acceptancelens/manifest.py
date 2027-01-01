"""Strict loading and bounded input inventory for P01 audit manifests."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any


MAX_MANIFEST_BYTES = 1_000_000
MAX_TREE_FILES = 256
MAX_FILE_BYTES = 1_000_000
MAX_TREE_BYTES = 10_000_000
MAX_AUDIT_INPUT_BYTES = 40_000_000
MAX_CASES = 20
MAX_SUITES = 2
MAX_REPETITIONS = 2
MAX_RUNS = MAX_CASES * MAX_SUITES * MAX_REPETITIONS
MAX_TIMEOUT_SECONDS = 60
MAX_TOTAL_BUDGET_SECONDS = 600
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ManifestError(ValueError):
    """Input manifest or referenced file tree is invalid or unsafe."""


@dataclass(frozen=True)
class LoadedManifest:
    path: Path
    base: Path
    data: dict[str, Any]
    contract_path: Path
    variants: tuple[dict[str, Any], ...]
    suites: tuple[dict[str, Any], ...]
    inputs: tuple[dict[str, str | int], ...]
    fingerprint: str


def _pairs_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ManifestError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _require_keys(
    value: dict[str, Any], expected: set[str], context: str, *, optional: set[str] | None = None
) -> None:
    optional = optional or set()
    missing = expected - value.keys()
    extra = value.keys() - expected - optional
    if missing or extra:
        details = []
        if missing:
            details.append("missing " + ", ".join(sorted(missing)))
        if extra:
            details.append("unknown " + ", ".join(sorted(extra)))
        raise ManifestError(f"{context}: " + "; ".join(details))


def _safe_relative_path(base: Path, value: Any, context: str) -> Path:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ManifestError(f"{context}: expected a non-empty relative POSIX path")
    windows_path = PureWindowsPath(value)
    rel = Path(value)
    if windows_path.is_absolute() or windows_path.drive or rel.is_absolute():
        raise ManifestError(f"{context}: absolute paths are not allowed")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise ManifestError(f"{context}: empty, dot, or parent path components are not allowed")
    current = base
    for part in value.split("/"):
        current = current / part
        try:
            mode = current.lstat().st_mode
        except OSError as exc:
            raise ManifestError(f"{context}: path does not exist: {value}") from exc
        if stat.S_ISLNK(mode):
            raise ManifestError(f"{context}: symlinks are not allowed: {value}")
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ManifestError(f"{context}: special files are not allowed: {value}")
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(base):
        raise ManifestError(f"{context}: path escapes the manifest directory")
    return resolved


def _inventory(path: Path, context: str) -> list[tuple[str, Path, int]]:
    if path.is_file():
        entries = [(path.name, path, path.stat().st_size)]
    else:
        entries: list[tuple[str, Path, int]] = []
        for root, dirs, files in os.walk(path, topdown=True, followlinks=False):
            root_path = Path(root)
            dirs.sort()
            files.sort()
            for name in list(dirs):
                item = root_path / name
                mode = item.lstat().st_mode
                if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                    raise ManifestError(f"{context}: symlink or special directory entry: {item.name}")
            for name in files:
                item = root_path / name
                mode = item.lstat().st_mode
                if not stat.S_ISREG(mode):
                    raise ManifestError(f"{context}: symlink or special file entry: {item.name}")
                size = item.stat().st_size
                if size > MAX_FILE_BYTES:
                    raise ManifestError(f"{context}: file exceeds {MAX_FILE_BYTES} bytes: {item.name}")
                entries.append((item.relative_to(path).as_posix(), item, size))
    if len(entries) > MAX_TREE_FILES:
        raise ManifestError(f"{context}: tree exceeds {MAX_TREE_FILES} files")
    if sum(size for _, _, size in entries) > MAX_TREE_BYTES:
        raise ManifestError(f"{context}: tree exceeds {MAX_TREE_BYTES} bytes")
    return sorted(entries, key=lambda entry: entry[0])


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _tree_digest(path: Path, entries: list[tuple[str, Path, int]]) -> str:
    digest = hashlib.sha256()
    for relative, file_path, _ in entries:
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(bytes.fromhex(_sha256_file(file_path)))
        digest.update(b"\n")
    return digest.hexdigest()


def _validate_id(value: Any, context: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ManifestError(f"{context}: invalid stable identifier")
    return value


def _validate_string_list(value: Any, context: str, *, nonempty: bool = True) -> list[str]:
    if not isinstance(value, list) or (nonempty and not value):
        raise ManifestError(f"{context}: expected a {'non-empty ' if nonempty else ''}list")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ManifestError(f"{context}: every item must be a non-empty string")
    if len(set(value)) != len(value):
        raise ManifestError(f"{context}: duplicate item")
    return value


def load_manifest(path: str | Path) -> LoadedManifest:
    manifest_path = Path(path).absolute()
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ManifestError("manifest must be a regular, non-symlink file")
    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ManifestError(f"manifest exceeds {MAX_MANIFEST_BYTES} bytes")
    base = manifest_path.parent.resolve(strict=True)
    manifest_path = manifest_path.resolve(strict=True)
    if not manifest_path.is_relative_to(base):
        raise ManifestError("manifest path is not contained in its parent directory")
    try:
        data = json.loads(
            manifest_path.read_text(encoding="utf-8"),
            object_pairs_hook=_pairs_no_duplicates,
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"cannot read manifest JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError("manifest root must be an object")
    _require_keys(
        data,
        {
            "schema_version",
            "audit_id",
            "task_id",
            "task_name",
            "contract_path",
            "requirements",
            "variants",
            "suites",
            "limits",
        },
        "manifest",
    )
    if data["schema_version"] != "0.1":
        raise ManifestError("unsupported schema_version; expected '0.1'")
    for field in ("audit_id", "task_id"):
        _validate_id(data[field], field)
    if not isinstance(data["task_name"], str) or not data["task_name"].strip():
        raise ManifestError("task_name must be a non-empty string")

    contract_path = _safe_relative_path(base, data["contract_path"], "contract_path")
    if not contract_path.is_file():
        raise ManifestError("contract_path must name a regular file")
    requirements = data["requirements"]
    if not isinstance(requirements, list) or not requirements:
        raise ManifestError("requirements must be a non-empty list")
    requirement_ids: set[str] = set()
    for index, requirement in enumerate(requirements):
        if not isinstance(requirement, dict):
            raise ManifestError(f"requirements[{index}] must be an object")
        _require_keys(requirement, {"id", "text"}, f"requirements[{index}]")
        requirement_id = _validate_id(requirement["id"], f"requirements[{index}].id")
        if requirement_id in requirement_ids:
            raise ManifestError(f"duplicate requirement id: {requirement_id}")
        requirement_ids.add(requirement_id)
        if not isinstance(requirement["text"], str) or not requirement["text"].strip():
            raise ManifestError(f"requirements[{index}].text must be a non-empty string")

    variant_items = data["variants"]
    suite_items = data["suites"]
    if not isinstance(variant_items, list) or not 1 <= len(variant_items) <= MAX_CASES:
        raise ManifestError(f"variants must contain between 1 and {MAX_CASES} cases")
    if not isinstance(suite_items, list) or not 1 <= len(suite_items) <= MAX_SUITES:
        raise ManifestError(f"suites must contain between 1 and {MAX_SUITES} suites")

    variants: list[dict[str, Any]] = []
    case_ids: set[str] = set()
    tree_roots: list[Path] = []
    inputs: list[dict[str, str | int]] = []
    contract_entries = _inventory(contract_path, "contract")
    inputs.append(
        {
            "kind": "contract",
            "path": str(Path(data["contract_path"]).as_posix()),
            "sha256": _tree_digest(contract_path, contract_entries),
            "file_count": len(contract_entries),
            "bytes": sum(size for _, _, size in contract_entries),
        }
    )
    for index, item in enumerate(variant_items):
        if not isinstance(item, dict):
            raise ManifestError(f"variants[{index}] must be an object")
        _require_keys(
            item,
            {"case_id", "source_dir", "expected_label", "affected_requirement_ids", "oracle_evidence_path", "label_rationale"},
            f"variants[{index}]",
            optional={"suggested_behavioral_check"},
        )
        case_id = _validate_id(item["case_id"], f"variants[{index}].case_id")
        if case_id in case_ids:
            raise ManifestError(f"duplicate case_id: {case_id}")
        case_ids.add(case_id)
        if item["expected_label"] not in {"VALID", "INVALID"}:
            raise ManifestError(f"variants[{index}].expected_label must be VALID or INVALID")
        affected = _validate_string_list(item["affected_requirement_ids"], f"variants[{index}].affected_requirement_ids")
        if not set(affected).issubset(requirement_ids):
            raise ManifestError(f"variants[{index}] refers to an unknown requirement id")
        if not isinstance(item["label_rationale"], str) or not item["label_rationale"].strip():
            raise ManifestError(f"variants[{index}].label_rationale must be a non-empty string")
        suggestion = item.get("suggested_behavioral_check")
        if suggestion is not None and (not isinstance(suggestion, str) or not suggestion.strip()):
            raise ManifestError(f"variants[{index}].suggested_behavioral_check must be a non-empty string when supplied")
        source_path = _safe_relative_path(base, item["source_dir"], f"variants[{index}].source_dir")
        if not source_path.is_dir():
            raise ManifestError(f"variants[{index}].source_dir must name a directory")
        oracle_path = _safe_relative_path(base, item["oracle_evidence_path"], f"variants[{index}].oracle_evidence_path")
        if not oracle_path.is_file():
            raise ManifestError(f"variants[{index}].oracle_evidence_path must name a regular file")
        source_entries = _inventory(source_path, f"variant {case_id}")
        oracle_entries = _inventory(oracle_path, f"oracle {case_id}")
        if not source_entries:
            raise ManifestError(f"variant {case_id} source directory is empty")
        variants.append({**item, "source_path": source_path, "oracle_path": oracle_path})
        tree_roots.append(source_path)
        inputs.append(
            {
                "kind": "variant_source",
                "case_id": case_id,
                "path": item["source_dir"],
                "sha256": _tree_digest(source_path, source_entries),
                "file_count": len(source_entries),
                "bytes": sum(size for _, _, size in source_entries),
            }
        )
        inputs.append(
            {
                "kind": "oracle_evidence",
                "case_id": case_id,
                "path": item["oracle_evidence_path"],
                "sha256": _tree_digest(oracle_path, oracle_entries),
                "file_count": len(oracle_entries),
                "bytes": sum(size for _, _, size in oracle_entries),
            }
        )

    suites: list[dict[str, Any]] = []
    suite_ids: set[str] = set()
    for index, item in enumerate(suite_items):
        if not isinstance(item, dict):
            raise ManifestError(f"suites[{index}] must be an object")
        _require_keys(
            item,
            {"suite_id", "test_dir", "pytest_config_path", "required_test_ids", "allow_additional_tests", "reviewer_note"},
            f"suites[{index}]",
        )
        suite_id = _validate_id(item["suite_id"], f"suites[{index}].suite_id")
        if suite_id in suite_ids:
            raise ManifestError(f"duplicate suite_id: {suite_id}")
        suite_ids.add(suite_id)
        test_dir = _safe_relative_path(base, item["test_dir"], f"suites[{index}].test_dir")
        config_path = _safe_relative_path(base, item["pytest_config_path"], f"suites[{index}].pytest_config_path")
        if not test_dir.is_dir() or not config_path.is_file():
            raise ManifestError(f"suite {suite_id}: test_dir must be a directory and pytest_config_path a file")
        if not config_path.is_relative_to(test_dir):
            raise ManifestError(f"suite {suite_id}: pytest_config_path must be inside test_dir")
        required_ids = _validate_string_list(item["required_test_ids"], f"suites[{index}].required_test_ids")
        if type(item["allow_additional_tests"]) is not bool:
            raise ManifestError(f"suite {suite_id}: allow_additional_tests must be boolean")
        if not isinstance(item["reviewer_note"], str):
            raise ManifestError(f"suite {suite_id}: reviewer_note must be a string")
        test_entries = _inventory(test_dir, f"suite {suite_id}")
        if not test_entries:
            raise ManifestError(f"suite {suite_id} test directory is empty")
        suites.append({**item, "test_path": test_dir, "config_path": config_path})
        tree_roots.append(test_dir)
        inputs.append(
            {
                "kind": "suite",
                "suite_id": suite_id,
                "path": item["test_dir"],
                "sha256": _tree_digest(test_dir, test_entries),
                "file_count": len(test_entries),
                "bytes": sum(size for _, _, size in test_entries),
            }
        )

    for index, left in enumerate(tree_roots):
        for right in tree_roots[index + 1 :]:
            if left == right or left.is_relative_to(right) or right.is_relative_to(left):
                raise ManifestError("variant source and suite directories must not overlap")

    limits = data["limits"]
    if not isinstance(limits, dict):
        raise ManifestError("limits must be an object")
    _require_keys(limits, {"per_run_timeout_seconds", "total_budget_seconds", "repetitions"}, "limits")
    for key, upper in (
        ("per_run_timeout_seconds", MAX_TIMEOUT_SECONDS),
        ("total_budget_seconds", MAX_TOTAL_BUDGET_SECONDS),
        ("repetitions", MAX_REPETITIONS),
    ):
        value = limits[key]
        lower = 1
        if type(value) is not int or not lower <= value <= upper:
            raise ManifestError(f"limits.{key} must be an integer from {lower} to {upper}")
    if len(variant_items) * len(suite_items) * limits["repetitions"] > MAX_RUNS:
        raise ManifestError(f"run count exceeds {MAX_RUNS}")
    if sum(int(item["bytes"]) for item in inputs) > MAX_AUDIT_INPUT_BYTES:
        raise ManifestError(f"audit inputs exceed {MAX_AUDIT_INPUT_BYTES} bytes in total")

    manifest_sha = _sha256_file(manifest_path)
    inputs.insert(
        0,
        {
            "kind": "manifest",
            "path": manifest_path.name,
            "sha256": manifest_sha,
            "file_count": 1,
            "bytes": manifest_path.stat().st_size,
        },
    )
    fingerprint = hashlib.sha256(
        "\n".join(f"{item['kind']}:{item.get('case_id', item.get('suite_id', ''))}:{item['sha256']}" for item in inputs).encode("utf-8")
    ).hexdigest()
    return LoadedManifest(
        path=manifest_path,
        base=base,
        data=data,
        contract_path=contract_path,
        variants=tuple(variants),
        suites=tuple(suites),
        inputs=tuple(inputs),
        fingerprint=fingerprint,
    )


def verify_inputs_unchanged(loaded: LoadedManifest) -> bool:
    try:
        for item in loaded.inputs:
            kind = item["kind"]
            if kind == "manifest":
                if _sha256_file(loaded.path) != item["sha256"]:
                    return False
                continue
            elif kind == "contract":
                path = loaded.contract_path
            elif kind == "variant_source":
                path = next(row["source_path"] for row in loaded.variants if row["case_id"] == item["case_id"])
            elif kind == "oracle_evidence":
                path = next(row["oracle_path"] for row in loaded.variants if row["case_id"] == item["case_id"])
            else:
                path = next(row["test_path"] for row in loaded.suites if row["suite_id"] == item["suite_id"])
            entries = _inventory(path, str(item["kind"]))
            if _tree_digest(path, entries) != item["sha256"]:
                return False
    except (OSError, ManifestError, StopIteration):
        return False
    return True
