import os
import shlex
import sys
import time
from pathlib import Path
import shutil

import pytest

import acceptancelens.runner as runner
from acceptancelens.runner import AuditError, _aggregate, _ab_transitions, _run_bounded, _run_one, run_audit, validate_pytest_runtime
from helpers import write_audit_inputs


def test_real_pytest_accept_and_input_integrity(tmp_path: Path) -> None:
    source = "from solution import value\n\ndef test_value():\n    assert value() == 1\n"
    manifest, output = write_audit_inputs(tmp_path, source, repetitions=2)
    results = run_audit(manifest, output, trusted_local=True)
    from acceptancelens.report import validate_result_evidence, write_reports

    validate_result_evidence(results, output)
    write_reports(results, output, output / "report.html", output / "report.md")
    assert results["input_integrity"]["originals_unchanged"] is True
    assert results["case_results"][0]["suites"]["suite-1"]["observed_decision"] == "ACCEPT"
    assert results["completed_runs"] == 2


def test_collection_error_is_inconclusive_outside_labeled_demo_set(tmp_path: Path) -> None:
    run = run_infrastructure_probe(tmp_path, "def test_value(:\n    assert True\n", ["test_sample::test_value"])
    assert run["decision"] == "INCONCLUSIVE"
    assert any(code in {"COLLECTION_ERROR_OR_SKIP", "REQUIRED_TESTS_MISSING", "PYTEST_USAGE_OR_COLLECTION_ERROR"} for code in run["reason_codes"])


def test_real_timeout_is_inconclusive(tmp_path: Path) -> None:
    run = run_infrastructure_probe(tmp_path, "import time\n\ndef test_value():\n    time.sleep(3)\n", ["test_sample::test_value"], timeout=1)
    assert run["timed_out"] is True
    assert run["decision"] == "INCONCLUSIVE"
    assert "TIMEOUT" in run["reason_codes"]


def test_descendant_held_pipe_timeout_is_bounded_and_cleanup_is_recorded(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("process-group descendant behavior is verified on POSIX only")
    sleep = shutil.which("sleep")
    if not sleep:
        pytest.skip("sleep executable is unavailable")
    env = {**os.environ, "PATH": "/usr/bin:/bin"}
    child = _run_bounded(["/bin/sh", "-c", f"{sleep} 2 &"], tmp_path, env, 0.25, tmp_path / "descendant.log")
    assert child["timed_out"] is True
    assert child["leader_exited"] is True
    assert child["cleanup_attempted"] is True
    assert child["cleanup_confirmed"] is True
    assert child["elapsed_seconds"] <= 1.0
    assert child["process_group_check_supported"] is True
    assert child["process_group_checked_after_leader_exit"] is True

    ordinary = _run_bounded([sleep, "2"], tmp_path, env, 0.25, tmp_path / "timeout.log")
    assert ordinary["timed_out"] is True
    assert ordinary["leader_exited"] is True
    assert ordinary["elapsed_seconds"] <= 1.0

    normal = _run_bounded([sleep, "0.05"], tmp_path, env, 1.0, tmp_path / "normal.log")
    assert normal["timed_out"] is False
    assert normal["cleanup_attempted"] is False
    assert normal["elapsed_seconds"] < 0.5
    assert normal["process_group_check_supported"] is True
    assert normal["process_group_checked_after_leader_exit"] is True
    assert normal["surviving_process_group_detected"] is False


def test_empty_pipe_leader_exit_race_always_checks_process_group(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("process-group completion checks are POSIX-specific")
    env = {**os.environ, "PATH": "/usr/bin:/bin"}
    for index in range(24):
        outcome = _run_bounded(
            [sys.executable, "-c", "print('finished')"],
            tmp_path,
            env,
            2.0,
            tmp_path / f"race-{index:02d}.log",
        )
        assert outcome["timed_out"] is False
        assert outcome["process_group_checked_after_leader_exit"] is True
        assert outcome["surviving_process_group_detected"] is False


def _silent_child_source(marker: Path) -> str:
    probe = f'(/bin/sleep 0.4; printf late-effect > {shlex.quote(str(marker))}) >/dev/null 2>&1 & printf "%s" "$!" > child-pid.txt'
    return f"import subprocess\ndef test_value():\n    subprocess.run(['/bin/sh', '-c', {probe!r}], check=True)\n"


def test_silent_delayed_child_is_inconclusive_and_does_not_write_marker_after_return(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("process-group descendant behavior is verified on POSIX only")
    marker = tmp_path / "late-effect.txt"
    run = run_infrastructure_probe(tmp_path / "silent-child", _silent_child_source(marker), ["test_sample::test_value"])
    assert run["process_group_checked_after_leader_exit"] is True
    assert run["surviving_process_group_detected"] is True
    assert run["decision"] == "INCONCLUSIVE"
    assert "DESCENDANT_REMAINS_AFTER_LEADER_EXIT" in run["reason_codes"]
    assert not marker.exists()
    time.sleep(0.55)
    assert not marker.exists()


def test_cleanup_uncertainty_never_accepts_surviving_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name != "posix":
        pytest.skip("process-group descendant behavior is verified on POSIX only")
    marker = tmp_path / "late-effect.txt"
    monkeypatch.setattr(runner, "_cleanup_process_group", lambda process: (False, "none", True))
    run = run_infrastructure_probe(tmp_path / "uncertain-child", _silent_child_source(marker), ["test_sample::test_value"])
    assert run["surviving_process_group_detected"] is True
    assert run["decision"] == "INCONCLUSIVE"
    assert "DESCENDANT_REMAINS_AFTER_LEADER_EXIT" in run["reason_codes"]
    assert "CLEANUP_UNCERTAIN" in run["reason_codes"]
    time.sleep(0.55)
    assert marker.read_text(encoding="utf-8") == "late-effect"


@pytest.mark.parametrize(
    ("name", "source", "expected_decision"),
    [
        (
            "nonstrict-xpass",
            "import pytest\n@pytest.mark.xfail(strict=False)\ndef test_value():\n    assert True\n",
            "INCONCLUSIVE",
        ),
        (
            "strict-xpass",
            "import pytest\n@pytest.mark.xfail(strict=True)\ndef test_value():\n    assert True\n",
            "INCONCLUSIVE",
        ),
        (
            "xfail",
            "import pytest\n@pytest.mark.xfail(strict=False)\ndef test_value():\n    assert False\n",
            "INCONCLUSIVE",
        ),
        (
            "skip",
            "import pytest\n@pytest.mark.skip(reason='not exercised')\ndef test_value():\n    assert True\n",
            "INCONCLUSIVE",
        ),
        (
            "ordinary-assertion",
            "def test_value():\n    assert False\n",
            "REJECT",
        ),
        (
            "runtime-error",
            "def test_value():\n    raise RuntimeError('test-side dependency unavailable')\n",
            "INCONCLUSIVE",
        ),
        (
            "setup-error",
            "import pytest\n@pytest.fixture\ndef dependency():\n    raise RuntimeError('setup unavailable')\ndef test_value(dependency):\n    assert True\n",
            "INCONCLUSIVE",
        ),
        (
            "teardown-error",
            "import pytest\n@pytest.fixture\ndef dependency():\n    yield\n    raise RuntimeError('teardown unavailable')\ndef test_value(dependency):\n    assert True\n",
            "INCONCLUSIVE",
        ),
        (
            "expected-exception",
            "import pytest\ndef operation():\n    raise ValueError('expected')\ndef test_value():\n    with pytest.raises(ValueError):\n        operation()\n",
            "ACCEPT",
        ),
    ],
)
def test_real_phase_outcomes_keep_ambiguous_exceptions_inconclusive(
    tmp_path: Path, name: str, source: str, expected_decision: str
) -> None:
    run = run_infrastructure_probe(tmp_path / name, source, ["test_sample::test_value"])
    assert run["decision"] == expected_decision
    if name in {"nonstrict-xpass", "strict-xpass", "xfail", "skip"}:
        assert any("XFAIL" in reason or "SKIP" in reason for reason in run["reason_codes"])
    if name in {"runtime-error", "setup-error", "teardown-error"}:
        assert "TEST_EXCEPTION_OR_INFRA_FAILURE" in run["reason_codes"]
    if name == "ordinary-assertion":
        assert run["reason_codes"] == ["ORDINARY_ASSERTION_FAILURE"]
    if name == "expected-exception":
        assert run["reason_codes"] == ["COMPLETE_SUCCESSFUL_RUN"]


def test_mixed_assertion_and_infrastructure_failure_is_inconclusive(tmp_path: Path) -> None:
    source = (
        "def test_behavioral_assertion():\n    assert False\n"
        "def test_infrastructure_exception():\n    raise RuntimeError('dependency unavailable')\n"
    )
    run = run_infrastructure_probe(
        tmp_path,
        source,
        ["test_sample::test_behavioral_assertion", "test_sample::test_infrastructure_exception"],
    )
    assert run["decision"] == "INCONCLUSIVE"
    assert "BEHAVIORAL_ASSERTION_FAILURE_PRESENT" in run["reason_codes"]
    assert "TEST_EXCEPTION_OR_INFRA_FAILURE" in run["reason_codes"]


def test_missing_recorder_and_conflicting_exit_fact_are_inconclusive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original_env = runner._minimal_env

    def missing_recorder_env(workspace: Path, source_dir: Path, recorder_path: Path, identity: dict) -> dict[str, str]:
        env = original_env(workspace, source_dir, recorder_path, identity)
        env["ACCEPTANCELENS_RECORDER_PATH"] = str(tmp_path / "outside-recorder.json")
        return env

    monkeypatch.setattr(runner, "_minimal_env", missing_recorder_env)
    missing = run_infrastructure_probe(tmp_path / "missing-recorder", "def test_value():\n    assert True\n", ["test_sample::test_value"])
    assert missing["decision"] == "INCONCLUSIVE"
    assert any("RECORDER" in reason for reason in missing["reason_codes"])

    monkeypatch.setattr(runner, "_minimal_env", original_env)
    original_run = runner._run_bounded

    def conflicting_exit(*args, **kwargs):
        outcome = original_run(*args, **kwargs)
        outcome["exit_code"] = 1
        return outcome

    monkeypatch.setattr(runner, "_run_bounded", conflicting_exit)
    conflict = run_infrastructure_probe(tmp_path / "conflicting-exit", "def test_value():\n    assert True\n", ["test_sample::test_value"])
    assert conflict["decision"] == "INCONCLUSIVE"
    assert "RECORDER_EXIT_CONFLICT" in conflict["reason_codes"]


def test_unsupported_pytest_version_has_clear_pre_execution_diagnostic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest, output = write_audit_inputs(tmp_path, "def test_value():\n    assert True\n")
    monkeypatch.setattr(runner.pytest, "__version__", "9.0.2")
    with pytest.raises(AuditError, match="requires pytest 9.2.0"):
        validate_pytest_runtime()
    with pytest.raises(AuditError, match="requires pytest 9.2.0"):
        run_audit(manifest, output, trusted_local=True)
    assert not output.exists()


def test_real_zero_tests_and_skip_xfail_xpass_are_inconclusive(tmp_path: Path) -> None:
    zero = run_infrastructure_probe(tmp_path / "zero", "helper = 1\n", ["test_sample::test_value"])
    assert zero["decision"] == "INCONCLUSIVE"
    assert "ZERO_TESTS" in zero["reason_codes"]

    mixed_source = (
        "import pytest\n"
        "@pytest.mark.skip(reason='demo skip')\n"
        "def test_skip():\n    assert True\n"
        "@pytest.mark.xfail(reason='demo xfail')\n"
        "def test_xfail():\n    assert False\n"
        "@pytest.mark.xfail(reason='demo xpass')\n"
        "def test_xpass():\n    assert True\n"
    )
    mixed = run_infrastructure_probe(
        tmp_path / "mixed",
        mixed_source,
        ["test_sample::test_skip", "test_sample::test_xfail", "test_sample::test_xpass"],
    )
    assert mixed["decision"] == "INCONCLUSIVE"
    assert mixed["test_summary"]["skipped_count"] == 2
    assert "XFAIL_OR_XPASS_PRESENT" in mixed["reason_codes"]


def test_staged_suite_mutation_is_inconclusive(tmp_path: Path) -> None:
    source = "from solution import value\n\ndef test_value():\n    assert value() == 1\n"
    mutating = (
        "from pathlib import Path\n"
        "from solution import value\n"
        "def test_value():\n"
        "    assert value() == 1\n"
        "    (Path(__file__).parent / 'pytest.ini').write_text('[pytest]\\n', encoding='utf-8')\n"
    )
    parent = tmp_path / "mutating"
    parent.mkdir()
    manifest, output = write_audit_inputs(parent, source)
    suite_file = manifest.parent / "suites" / "suite-1" / "test_sample.py"
    suite_file.write_text(mutating, encoding="utf-8")
    results = run_audit(manifest, output, trusted_local=True)
    run = results["case_results"][0]["suites"]["suite-1"]["repetitions"][0]
    assert run["decision"] == "INCONCLUSIVE"
    assert "STAGED_INPUTS_MUTATED" in run["reason_codes"]


def run_infrastructure_probe(
    parent: Path, test_source: str, required_test_ids: list[str], *, timeout: int = 5
) -> dict:
    parent.mkdir(parents=True, exist_ok=True)
    source = parent / "candidate"
    source.mkdir()
    (source / "solution.py").write_text("def value():\n    return 1\n", encoding="utf-8")
    tests = parent / "tests"
    tests.mkdir()
    config = tests / "pytest.ini"
    config.write_text("[pytest]\nxfail_strict=true\n", encoding="utf-8")
    (tests / "test_sample.py").write_text(test_source, encoding="utf-8")
    output = parent / "out"
    (output / "evidence").mkdir(parents=True)
    variant = {"case_id": "infra-probe", "source_path": source}
    suite = {
        "suite_id": "infra-suite",
        "test_path": tests,
        "config_path": config,
        "required_test_ids": required_test_ids,
        "allow_additional_tests": False,
    }
    return _run_one(variant, suite, 1, output, timeout)


def test_missing_trust_flag_and_existing_output_fail_closed(tmp_path: Path) -> None:
    source = "from solution import value\n\ndef test_value():\n    assert value() == 1\n"
    manifest, output = write_audit_inputs(tmp_path, source)
    with pytest.raises(AuditError, match="explicit --trusted-local"):
        run_audit(manifest, output, trusted_local=False)
    output.mkdir()
    with pytest.raises(AuditError, match="refusing to overwrite"):
        run_audit(manifest, output, trusted_local=True)


def test_repetition_disagreement_is_inconclusive_and_one_suite_has_no_ab_claim(tmp_path: Path) -> None:
    source = "from solution import value\n\ndef test_value():\n    assert value() == 1\n"
    manifest, _ = write_audit_inputs(tmp_path, source)
    from acceptancelens.manifest import load_manifest

    loaded = load_manifest(manifest)
    rows = [
        {"case_id": "case-1", "suite_id": "suite-1", "repetition": 1, "decision": "ACCEPT", "reason_codes": ["COMPLETE_SUCCESSFUL_RUN"], "evidence": {}},
        {"case_id": "case-1", "suite_id": "suite-1", "repetition": 2, "decision": "REJECT", "reason_codes": ["ORDINARY_TEST_FAILURE"], "evidence": {}},
    ]
    cases, _ = _aggregate(loaded, rows)
    assert cases[0]["suites"]["suite-1"]["observed_decision"] == "INCONCLUSIVE"
    assert "INCONSISTENT_REPETITIONS" in cases[0]["suites"]["suite-1"]["reason_codes"]
    assert _ab_transitions(cases, loaded.suites)["comparable"] is False


def test_aggregate_exposes_constant_decisions_and_preserves_unresolved_denominators() -> None:
    from acceptancelens.manifest import load_manifest

    loaded = load_manifest(Path(__file__).resolve().parents[1] / "demo" / "d1-dedupe" / "manifest.json")

    def rows_for(decision: str) -> list[dict]:
        return [
            {
                "case_id": variant["case_id"],
                "suite_id": suite["suite_id"],
                "repetition": 1,
                "decision": decision,
                "reason_codes": ["synthetic aggregation unit case"],
                "evidence": {},
            }
            for variant in loaded.variants
            for suite in loaded.suites
        ]

    _, always_accept = _aggregate(loaded, rows_for("ACCEPT"))
    planned_invalid = sum(variant["expected_label"] == "INVALID" for variant in loaded.variants)
    planned_valid = sum(variant["expected_label"] == "VALID" for variant in loaded.variants)
    assert all(summary["false_accepts"] == planned_invalid for summary in always_accept)
    assert all(summary["assessed_fraction_invalid"] == 1 for summary in always_accept)

    _, always_reject = _aggregate(loaded, rows_for("REJECT"))
    assert all(summary["false_rejects"] == planned_valid for summary in always_reject)
    assert all(summary["assessed_fraction_valid"] == 1 for summary in always_reject)

    _, all_abstain = _aggregate(loaded, rows_for("INCONCLUSIVE"))
    assert all(summary["assessed_fraction_valid"] == 0 for summary in all_abstain)
    assert all(summary["assessed_fraction_invalid"] == 0 for summary in all_abstain)
    assert all(summary["false_accept_rate"] is None and summary["false_reject_rate"] is None for summary in all_abstain)
