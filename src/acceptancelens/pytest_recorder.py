"""Minimal pytest 9.2 phase recorder used to reconcile run evidence."""

from __future__ import annotations

import json
import os
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any

import pytest


RECORDER_SCHEMA_VERSION = "1"


def _junit_test_id(nodeid: str) -> str:
    parts = nodeid.replace("\\", "/").split("::")
    module = PurePosixPath(parts[0]).with_suffix("").as_posix().replace("/", ".")
    if len(parts) > 2:
        module += "." + ".".join(parts[1:-1])
    return f"{module}::{parts[-1]}"


class _Recorder:
    def __init__(self, path: Path, identity: dict[str, Any]) -> None:
        self.path = path
        self.data: dict[str, Any] = {
            "schema_version": RECORDER_SCHEMA_VERSION,
            "pytest_version": pytest.__version__,
            "identity": identity,
            "session_started": False,
            "session_finished": False,
            "session_exit_code": None,
            "collected_test_ids": [],
            "collection_events": [],
            "reports": [],
            "internal_errors": [],
        }

    def pytest_sessionstart(self, session: Any) -> None:
        self.data["session_started"] = True

    def pytest_collectreport(self, report: Any) -> None:
        if report.failed or report.skipped:
            self.data["collection_events"].append(
                {
                    "nodeid": report.nodeid,
                    "outcome": report.outcome,
                    "detail": str(report.longrepr)[:2000] if report.longrepr else "",
                }
            )

    def pytest_collection_finish(self, session: Any) -> None:
        self.data["collected_test_ids"] = [_junit_test_id(item.nodeid) for item in session.items]

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: Any, call: Any):
        outcome = yield
        report = outcome.get_result()
        exc_type = call.excinfo.type if call.excinfo is not None else None
        self.data["reports"].append(
            {
                "nodeid": _junit_test_id(report.nodeid),
                "pytest_nodeid": report.nodeid,
                "when": report.when,
                "outcome": report.outcome,
                "wasxfail": getattr(report, "wasxfail", None),
                "exception_type": (
                    f"{exc_type.__module__}.{exc_type.__qualname__}" if exc_type is not None else None
                ),
                "assertion_failure": bool(exc_type and issubclass(exc_type, AssertionError)),
                "xfail_marker_present": bool(list(item.iter_markers(name="xfail"))),
            }
        )

    def pytest_internalerror(self, excrepr: object, excinfo: object) -> None:
        self.data["internal_errors"].append(str(excrepr)[:2000])

    def pytest_sessionfinish(self, session: Any, exitstatus: int) -> None:
        self.data["session_finished"] = True
        self.data["session_exit_code"] = int(exitstatus)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def pytest_configure(config: Any) -> None:
    path_text = os.environ.get("ACCEPTANCELENS_RECORDER_PATH")
    identity_text = os.environ.get("ACCEPTANCELENS_RUN_IDENTITY")
    if not path_text or not identity_text:
        raise pytest.UsageError("AcceptanceLens recorder environment is incomplete")
    try:
        identity = json.loads(identity_text)
    except json.JSONDecodeError as exc:
        raise pytest.UsageError("AcceptanceLens run identity is invalid JSON") from exc
    if not isinstance(identity, dict):
        raise pytest.UsageError("AcceptanceLens run identity must be a JSON object")
    config.pluginmanager.register(_Recorder(Path(path_text), identity), "acceptancelens-phase-recorder")
