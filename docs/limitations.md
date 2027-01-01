# Limitations

- Expected labels and their evidence come from the reviewer. A manifest does not make a label true; independent review can disagree.
- A finite designed suite cannot prove a test suite correct or predict behavior on every implementation. D1 and D2 are synthetic demonstrations authored for this project.
- The engine records pytest outcomes; it does not generate test cases, semantic mutations, repair tests, or diagnose a root cause from one mismatch.
- Suite A/B comparisons are limited to the exact frozen cases, contract, labels, runner policy, and local environment shown in the report. No population accuracy, statistical significance, or production guarantee is reported.
- Only pytest is supported. The tool does not load arbitrary runner plug-ins. The operator must review `conftest.py`, pytest configuration, fixtures, and candidate code.
- `--trusted-local` is explicit execution consent, not a sandbox. Reviewed code can read or change anything the current user can access and can launch child processes. On POSIX, the runner checks the process group after the leader exits and attempts bounded cleanup if a descendant remains. Process-group checks cannot control escaped descendants, and cleanup uncertainty is reported as `INCONCLUSIVE`; hostile code is outside the guarantee.
- File-size, run-count, timeout, total-budget, output-log, and evidence-path caps limit ordinary mistakes; they are not a defense against adversarial code running with the same account.
- Linux x86_64 / Debian 13 was tested. Windows and macOS behavior is not verified. The report gives the exact environment for each run.
- Local logs and JUnit records can contain test output or machine metadata. The report includes sanitized console copies, while the separate raw evidence archive preserves unmodified bounded output. Review evidence before sharing it.
- The project name was checked with a bounded exact-name web search. This is not legal or trademark clearance.

- The included GIF is a transcript-rendered replay of a genuine timed PTY recording, not screen footage. The v0.1.2 independent review subsequently rendered the frozen reports and a local README preview in Chromium. See [verification](verification.md) for the scope and [showcase provenance](../showcase/README.md) for the public images. The curated public README has not been verified on GitHub's live renderer by that historical review.
- The customer starter is scoped to hashable strings; the frozen example wording is broader than that scope. The original inputs remain unchanged. See [verification](verification.md#limitations-and-release-boundary).
