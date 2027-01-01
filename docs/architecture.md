# Architecture

AcceptanceLens is a local CLI. Its custom code coordinates pytest; pytest remains the test engine.

```mermaid
flowchart TD
    A[Reviewed manifest] --> B[Strict schema and path preflight]
    B --> C[Freeze file digests and labels]
    C --> D[Copy one case and suite into a fresh workspace]
    D --> E[Run pinned pytest with bounded time and logs]
    E --> F[Parse JUnit and exit status conservatively]
    F --> G[Compare observation with reviewer label]
    G --> H[results.json]
    H --> I[Offline HTML and Markdown]
```

## Module responsibilities

- `manifest.py`: duplicate-key rejection, manifest validation, safe relative paths, symlink/special-file checks, file/count/byte caps, deterministic input digests, and post-run original-input checks.
- `runner.py`: fresh subprocess per case/suite/repetition, minimal environment, pytest launch with argv rather than a shell, timeout/process-group handling, bounded console capture, staged-input mutation checks, raw evidence receipts, and case/denominator aggregation. On POSIX it checks the original process group after the leader exits; a surviving descendant triggers bounded cleanup and an `INCONCLUSIVE` result.
- `classify.py`: JUnit parse validation and conservative `ACCEPT`, `REJECT`, or `INCONCLUSIVE` mapping using pytest 9.2.0's public exit-code enum.
- `snapshot.py`: canonical case, label, requirement, suite, input, and limit identity derived from the validated manifest and results.
- `report.py`: evidence path and digest validation, case-snapshot comparison, escaped self-contained HTML, and Markdown generated from the same JSON result.
- `cli.py`: `demo`, `audit`, and `report` commands. Execution requires `--trusted-local`.

## Data and trust boundaries

The manifest is the declared audit scope. The operator reviews the candidate code, tests, pytest configuration, behavioral contract, and oracle notes before running. The tool copies only those named trees to a temporary workspace. It does not import candidate code in the coordinator. The candidate and test code still run with local user privileges; copying and temporary directories do not create a security sandbox.

Each run writes a bounded raw console capture, command record, process outcome, and JUnit file under the new output directory. A sanitized console copy is used for the browsable report. Input hashes are recorded before execution and checked after all runs. `results.json` and the adjacent `case-snapshot.json` bind the case labels and requirement identity; report regeneration verifies that binding and recomputes classifications from raw evidence. The snapshot digest needs to be retained outside the output bundle for a durable trust anchor. A fully rewritten output bundle cannot authenticate itself.

No model, API, remote runner, service, database, or browser framework participates in normal execution.
