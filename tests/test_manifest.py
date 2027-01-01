import json
import os
import shutil
from pathlib import Path

import pytest

from acceptancelens.manifest import ManifestError, load_manifest, verify_inputs_unchanged


DEMO = Path(__file__).resolve().parents[1] / "demo" / "d1-dedupe" / "manifest.json"


def test_d1_manifest_loads_and_has_eight_cases_two_suites() -> None:
    loaded = load_manifest(DEMO)
    assert len(loaded.variants) == 8
    assert len(loaded.suites) == 2
    assert verify_inputs_unchanged(loaded)


def test_unknown_schema_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "case"
    shutil.copytree(DEMO.parent, root)
    path = root / "manifest.json"
    data = json.loads(path.read_text())
    data["schema_version"] = "99"
    path.write_text(json.dumps(data))
    with pytest.raises(ManifestError, match="unsupported schema_version"):
        load_manifest(path)


def test_parent_escape_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "case"
    shutil.copytree(DEMO.parent, root)
    path = root / "manifest.json"
    data = json.loads(path.read_text())
    data["variants"][0]["source_dir"] = "../outside"
    path.write_text(json.dumps(data))
    with pytest.raises(ManifestError, match="parent path components"):
        load_manifest(path)


def test_symlinked_variant_tree_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "case"
    shutil.copytree(DEMO.parent, root)
    variants = root / "variants"
    (variants / "valid-link").symlink_to(variants / "valid-set-loop", target_is_directory=True)
    path = root / "manifest.json"
    data = json.loads(path.read_text())
    data["variants"][0]["source_dir"] = "variants/valid-link"
    path.write_text(json.dumps(data))
    with pytest.raises(ManifestError, match="symlinks are not allowed"):
        load_manifest(path)


def test_duplicate_json_keys_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text('{"schema_version":"0.1","schema_version":"0.1"}', encoding="utf-8")
    with pytest.raises(ManifestError, match="duplicate JSON key"):
        load_manifest(path)


def test_duplicate_case_id_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "case"
    shutil.copytree(DEMO.parent, root)
    path = root / "manifest.json"
    data = json.loads(path.read_text())
    data["variants"][1]["case_id"] = data["variants"][0]["case_id"]
    path.write_text(json.dumps(data))
    with pytest.raises(ManifestError, match="duplicate case_id"):
        load_manifest(path)


def test_manifest_run_and_case_bounds_are_enforced(tmp_path: Path) -> None:
    root = tmp_path / "timeout-case"
    shutil.copytree(DEMO.parent, root)
    path = root / "manifest.json"
    data = json.loads(path.read_text())
    data["limits"]["per_run_timeout_seconds"] = 61
    path.write_text(json.dumps(data))
    with pytest.raises(ManifestError, match="per_run_timeout_seconds"):
        load_manifest(path)

    root = tmp_path / "case-count"
    shutil.copytree(DEMO.parent, root)
    path = root / "manifest.json"
    data = json.loads(path.read_text())
    extra = dict(data["variants"][0])
    data["variants"] = [dict(data["variants"][0], case_id=f"case-{index}") for index in range(21)]
    path.write_text(json.dumps(data))
    with pytest.raises(ManifestError, match="between 1 and 20 cases"):
        load_manifest(path)


def test_special_files_in_input_trees_are_rejected(tmp_path: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("named pipes are not available on this platform")
    root = tmp_path / "case"
    shutil.copytree(DEMO.parent, root)
    os.mkfifo(root / "variants" / "valid-set-loop" / "pipe")
    with pytest.raises(ManifestError, match="special file entry"):
        load_manifest(root / "manifest.json")


def test_input_change_is_detected(tmp_path: Path) -> None:
    root = tmp_path / "case"
    shutil.copytree(DEMO.parent, root)
    loaded = load_manifest(root / "manifest.json")
    source_file = root / "variants" / "valid-set-loop" / "solution.py"
    source_file.write_text("def dedupe_events(events): return events\n", encoding="utf-8")
    assert not verify_inputs_unchanged(loaded)
