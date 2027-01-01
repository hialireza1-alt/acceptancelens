<p align="center"><img src="assets/banner.svg" alt="AcceptanceLens: a local acceptance-suite audit workbench" width="100%"></p>

# AcceptanceLens

**Your tests passed. Did they make the right decision?**

AcceptanceLens audits the tests that judge Python coding-agent output. It runs the same reviewed pytest suite against valid alternative implementations and known semantic defects to expose false accepts, false rejects, and inconclusive results.

[Quick start](#quick-start) · [Engineering case study](docs/case-study.md) · [Architecture](docs/architecture.md) · [Verification](docs/verification.md)

## A test suite can be wrong in both directions

In the included event-deduplication case study, a test suite accepted code that modified its input and rejected two correct alternatives simply because they did not use a preferred source-code token. Both errors matter when a coding agent is free to choose its implementation.

| Same 8 labeled cases | Original suite | Revised suite |
|---|---:|---:|
| Correct decisions | 5/8 | 8/8 |
| False accepts | 1 | 0 |
| False rejects | 2 | 0 |
| Inconclusive | 0 | 0 |

![Measured original-versus-revised comparison on the authored D1 cases](showcase/d1/before-after.svg)

The revised suite checks the behavioral contract rather than a preferred implementation. These results are measured on a deliberately authored case set; they do not establish general accuracy or customer outcomes. [Inspect the full case matrix](showcase/d1/case-matrix.csv).

## From a green test to an actionable finding

![Actual v0.1.2 audit report rendered in Chromium during independent review](showcase/independent/d1-desktop-top.png)

*Actual independent browser render of the accepted v0.1.2 report. [Mobile view](showcase/independent/d1-mobile-top.png) · [Separate routing example](showcase/independent/d2-desktop-top.png). These are static screenshots; generate the local report to explore the evidence.*

A concrete finding in D1 is `invalid-mutates-input`: a known contract violation accepted by the original suite. The corresponding behavioral check uses repeated event IDs and verifies input preservation. The original and revised tests, labeled variants, oracle notes and results are included for inspection.

- [Original suite](demo/d1-dedupe/suites/suite-a/test_events.py) and [revised suite](demo/d1-dedupe/suites/suite-b/test_events.py)
- [Counterexample](demo/d1-dedupe/variants/invalid-mutates-input/solution.py) and [label justification](demo/d1-dedupe/oracles/invalid-mutates-input.md)
- [Complete case study](docs/case-study.md), including the manual pytest baseline

<details><summary>Replay the recorded terminal demonstration (28 seconds)</summary>

![Transcript-rendered replay of a genuine final-code PTY recording](showcase/demo-replay.gif)

[Text transcript](showcase/demo-final-transcript.txt). This is a transcript-rendered replay, not live screen footage.

</details>

## Quick start

Tested on Debian 13 / Linux x86_64 with CPython 3.12.16, pytest 9.2.0 and uv 0.13.15. Dependency installation may require network access. Normal local execution does not use models or network services.

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.lock
PYTHONPATH=src .venv/bin/python -m acceptancelens demo --out ./out --trusted-local
```

Open `out/index.html` locally. To try an additional small audit using the included starter:

```bash
PYTHONPATH=src .venv/bin/python -m acceptancelens audit \
  --spec ./templates/customer-audit/manifest.json \
  --out ./customer-audit-output --trusted-local
```

Use new output directories. Add `--strict` to return exit code 2 for mismatches or inconclusive outcomes. Run the product tests with `PYTHONPATH=src .venv/bin/python -m pytest -q`.

The starter is a string-input example; its frozen contract wording is broader than the reviewed oracle domain. See [the scope note](docs/verification.md#limitations-and-release-boundary).

**Security boundary:** `--trusted-local` is explicit consent to execute reviewed candidate and test code under your account. It is not a sandbox. Do not run unknown or hostile submissions. Read [limitations](docs/limitations.md) first.

## How it works

```mermaid
flowchart LR
    A[Contract + labeled cases] --> B[Frozen manifest]
    B --> C[Fresh workspace per run]
    C --> D[pytest + execution evidence]
    D --> E[Conservative decision mapping]
    E --> F[Two-sided audit report]
```

| Decision | Meaning |
|---|---|
| ACCEPT | Successful run with required evidence and test identity checks. |
| REJECT | Ordinary assertion failure with consistent evidence. |
| INCONCLUSIVE | Infrastructure error, timeout, ambiguous evidence, or another unsupported outcome. |

AcceptanceLens reuses pytest rather than creating another test engine. It binds the reviewed labels and inputs to a case snapshot, compares outcomes with those labels, and generates HTML, JSON and CSV evidence. It does not infer ground truth or automatically fix tests. [Read the architecture](docs/architecture.md) and [manifest format](docs/spec-schema.md).

## Engineering evidence

| Verification of frozen v0.1.2 | Observed result |
|---|---:|
| Product tests in a separate reviewer execution | 61/61 passed |
| Fresh audit subprocesses | 50/50 reproduced |
| Defined corrective gates | 11/11 passed within scope |

The review dated 1 January 2027 reproduced the pinned environment offline, reconciled raw execution evidence and exercised targeted process-group and case-identity regressions. It was a separate AI-assisted review execution, not third-party certification. [Verification scope, limitations and original artifact hashes](docs/verification.md).

This repository is a curated distribution of the frozen source. Executable inputs and tests are unchanged. Raw private environment records are omitted; the included examples allow local regeneration of evidence. The published tree, when approved, will have its own identity distinct from the original archives.

## Design decisions and limitations

- **Two-sided evaluation:** valid alternatives matter as much as known defects. Mutation testing and ordinary test execution are useful complements, not displaced by this workbench.
- **Conservative evidence:** unresolved execution and infrastructure problems do not silently become behavioral failures. Unkeyed hashes are not a substitute for a detached trusted anchor.
- **Bounded scope:** Python/pytest, reviewed local fixtures, reviewer-supplied labels; no sandbox or claim of general correctness, speed advantage or customer traction.

[Comparison with alternatives](docs/competitive-decision.md) · [Dependency licenses](docs/dependencies.md) · [Showcase provenance](showcase/README.md) · [Full limitations](docs/limitations.md)

Reproducible bug reports and technical feedback are welcome through the repository's approved collaboration channels. Please do not disclose private code, credentials or production data.

## License

[MIT](LICENSE).
