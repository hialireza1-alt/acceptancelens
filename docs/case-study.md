# Case Study — A Suite Can Be Wrong in Both Directions

This is an intentionally authored demonstration, not a customer incident. The D1 contract is to deduplicate events by ID, keep the first event and its order, preserve the input, return a new list, and keep different IDs distinct when payloads match.

## Measured D1 results

| Suite | Valid accepted | Valid rejected | Invalid accepted | Invalid rejected | Unresolved |
|---|---:|---:|---:|---:|---:|
| Suite A | 1 | 2 | 1 | 4 | 0 |
| Suite B | 3 | 0 | 0 | 5 | 0 |

Both suites ran the same eight frozen cases twice (32 subprocesses). Suite A falsely rejected two valid alternatives because its source-name assertion requires a `seen` token. It falsely accepted `invalid-mutates-input` because its tests use unique IDs and never observe the side effect. Suite B checked the behavioral contract, including fresh-list identity, and classified each designed case as labeled. Its zero errors apply to these authored cases only; they are not population estimates or evidence of unseen generalization.

## Transfer check

D2 is a separate routing task with two valid variants and three semantic defects. Its behavioral suite accepted both valid variants and rejected all three defects across two repetitions (10 subprocesses, zero unresolved). The added independent counterexample returns `worker-a` even when asked for supported `worker-b`; the suite checks that the exact supported route and unchanged task ID are returned.

## Manual workflow comparison

The companion evidence archive contains a direct pytest-only replay of the exact frozen D1 inputs and repetition count. Both paths executed 32 pytest processes and produced the same 16-cell verdict matrix. Direct pytest took 20.831 seconds; one isolated AcceptanceLens D1 run took 20.82 seconds. The manual path then needed a human-reconciled matrix and a small formatter for JSON/Markdown/HTML; those artifacts do not revalidate summary counts against raw JUnit or record pytest phase facts. Preparation, hands-on bookkeeping and report-authoring time were not measured, so this is not a human labor-saving claim or performance benchmark.

## Frozen identity and limits

The [case freeze](CASE_FREEZE_v0.1.1.json) records exact manifest, label, oracle, variant, and suite identities before the v0.1.1 comparative runs. The independent review probes are disclosed regression cases, not unseen holdout evidence. The D1/D2 reports link per-run command records, recorder JSON, JUnit XML, and logs.

## Public distribution note

The historical evidence archive is preserved privately. This curated repository retains the case matrices, original demo inputs and selected screenshots. Run the included demos to regenerate the reports and per-run evidence locally. See [independent verification](verification.md).
