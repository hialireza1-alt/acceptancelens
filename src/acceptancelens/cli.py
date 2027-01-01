"""Command-line interface for the P01 AcceptanceLens workbench."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .report import ReportError, report_from_json, write_reports
from .runner import AuditError, run_audit, validate_pytest_runtime


def _display_path(path: str | Path) -> str:
    target = Path(path).absolute()
    try:
        return target.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return str(target)


def _summary(results: dict[str, Any]) -> str:
    lines = [
        f"{results['task_name']} ({results['audit_id']}) — {results['audit_status']}",
        f"Cases: {len(results['case_results'])}; runs: {results['completed_runs']}/{results['planned_runs']}",
    ]
    for row in results["suite_summaries"]:
        lines.append(
            f"{row['suite_id']}: false accepts={row['false_accepts']}, false rejects={row['false_rejects']}, "
            f"unresolved={row['unresolved_valid'] + row['unresolved_invalid']}"
        )
    return "\n".join(lines)


def _write_demo_index(output: Path, results_by_task: list[tuple[str, dict[str, Any]]]) -> None:
    lines = ["# AcceptanceLens demo results", "", "Generated from the exact `results.json` files linked below.", ""]
    cards = []
    for label, results in results_by_task:
        rel = label
        lines += [
            f"## {label}",
            "",
            f"- Status: **{results['audit_status']}**",
            f"- Cases: {len(results['case_results'])}; runs: {results['completed_runs']}/{results['planned_runs']}",
            f"- HTML: [{label}/report.html]({rel}/report.html)",
            f"- Markdown: [{label}/report.md]({rel}/report.md)",
            f"- JSON: [{label}/results.json]({rel}/results.json)",
            "",
        ]
        cards.append(
            f"<article><h2>{label}</h2><p>Status: {results['audit_status']} · "
            f"{len(results['case_results'])} cases · {results['completed_runs']}/{results['planned_runs']} runs</p>"
            f"<p><a href='{label}/report.html'>Open report</a> · "
            f"<a href='{label}/results.json'>Open JSON</a></p></article>"
        )
    (output / "README.md").write_text("\n".join(lines), encoding="utf-8")
    index = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AcceptanceLens demo</title><style>body{font:16px/1.5 system-ui;background:#f2f5f9;color:#17243b;margin:0}main{max-width:900px;margin:30px auto;padding:20px}header,article{padding:20px;border-radius:14px;margin:12px 0}header{background:#13233c;color:#fff}article{background:#fff;border:1px solid #d8e0e9}a{color:#1259a5}</style></head><body><main><header><h1>AcceptanceLens demo</h1><p>Review observed pytest decisions against reviewer-supplied labels.</p></header>""" + "".join(cards) + "</main></body></html>"
    (output / "index.html").write_text(index, encoding="utf-8")


def _make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="acceptancelens",
        description="Audit a reviewed local pytest acceptance suite against labeled variants.",
    )
    parser.add_argument("--version", action="version", version=f"AcceptanceLens {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="run the built-in D1 and D2 designed demonstrations")
    demo.add_argument("--out", required=True, type=Path, help="new output directory; existing paths are never overwritten")
    demo.add_argument("--trusted-local", action="store_true", help="confirm execution of the reviewed local demo code")

    audit = commands.add_parser("audit", help="run one or two reviewed suites from a JSON audit manifest")
    audit.add_argument("--spec", required=True, type=Path, help="versioned JSON manifest")
    audit.add_argument("--out", required=True, type=Path, help="new output directory; existing paths are never overwritten")
    audit.add_argument("--trusted-local", action="store_true", help="confirm execution of reviewed local source and tests")
    audit.add_argument("--strict", action="store_true", help="return exit code 2 if any mismatch or inconclusive result is present")

    report = commands.add_parser("report", help="regenerate HTML and Markdown from an existing results.json")
    report.add_argument("--results", required=True, type=Path, help="audited results.json")
    report.add_argument("--out", required=True, type=Path, help="new .html output path; a sibling .md is also created")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _make_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "audit":
            results = run_audit(args.spec, args.out, trusted_local=args.trusted_local)
            output = args.out.absolute()
            write_reports(results, output, output / "report.html", output / "report.md")
            print(_summary(results))
            print(f"JSON: {_display_path(output / 'results.json')}")
            print(f"HTML: {_display_path(output / 'report.html')}")
            print(f"Markdown: {_display_path(output / 'report.md')}")
            if args.strict and any(
                row["false_accepts"] or row["false_rejects"] or row["unresolved_valid"] or row["unresolved_invalid"]
                for row in results["suite_summaries"]
            ):
                return 2
            return 0
        if args.command == "demo":
            if not args.trusted_local:
                raise AuditError("demo execution requires explicit --trusted-local consent")
            validate_pytest_runtime()
            output = args.out.absolute()
            if output.exists() or output.is_symlink():
                raise AuditError("output path already exists; refusing to overwrite evidence")
            output.parent.resolve(strict=True)
            output.mkdir(parents=False, exist_ok=False)
            demos = Path(__file__).resolve().parents[2] / "demo"
            results_by_task: list[tuple[str, dict[str, Any]]] = []
            for label in ("d1-dedupe", "d2-routing"):
                results = run_audit(demos / label / "manifest.json", output / label, trusted_local=True)
                write_reports(results, output / label, output / label / "report.html", output / label / "report.md")
                results_by_task.append((label, results))
                print(_summary(results))
            _write_demo_index(output, results_by_task)
            print(f"Demo index: {_display_path(output / 'index.html')}")
            print(f"Demo summary: {_display_path(output / 'README.md')}")
            return 0
        if args.command == "report":
            html_path, markdown_path = report_from_json(args.results, args.out)
            print(f"HTML: {_display_path(html_path)}")
            print(f"Markdown: {_display_path(markdown_path)}")
            return 0
    except (AuditError, ReportError, OSError, ValueError) as exc:
        print(f"acceptancelens: error: {exc}", file=sys.stderr)
        return 2
    parser.error("unknown command")
    return 2
