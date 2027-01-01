# Audit Manifest v0.1

The JSON manifest uses `schema_version: "0.1"`. Unknown and missing keys, duplicate JSON keys, duplicate IDs, unsupported values, unsafe paths, and excessive bounds fail before execution.

## Result and case snapshot

AcceptanceLens 0.1.2 emits results schema `0.3` and an adjacent `case-snapshot.json`. The snapshot records the manifest digest, input fingerprint and inventory, audit/task identity, requirements, suite definitions, reviewed case labels and rationales, and execution limits. Its canonical JSON SHA-256 is referenced from `results.json`; the report validator also checks that the snapshot payload matches those result fields before recomputing decisions and aggregates.

The digest stored inside the same output bundle detects a result-only relabel or inconsistent snapshot edit. It is not a signature. To trust the identity across a fully rewritten bundle, retain the canonical snapshot digest and manifest digest separately in a version-controlled or independently held freeze record.

## Top-level fields

| Field | Meaning |
|---|---|
| `audit_id`, `task_id`, `task_name` | Stable identifiers and display name |
| `contract_path` | Relative path to the reviewer-written behavioral contract |
| `requirements[]` | Unique requirement IDs and human-readable contract text |
| `variants[]` | Case ID, relative source directory, expected `VALID`/`INVALID` label, affected requirement IDs, oracle-evidence path, and label rationale |
| `suites[]` | Suite ID, relative test directory, pytest config path within that directory, required JUnit test IDs, whether additional IDs are allowed, and reviewer note |
| `limits` | Per-run timeout, total wall-clock budget, and repetitions |

`source_dir`, `test_dir`, `contract_path`, `oracle_evidence_path`, and `pytest_config_path` are relative POSIX paths beneath the manifest directory. Absolute paths, `..`, symlinks, special files, and overlapping source/test trees are rejected. All candidate and test files must be reviewed before execution.

## Fixed caps

- 1–20 labeled cases, 1–2 suites, 1–2 repetitions, and at most 80 total runs.
- Per-run timeout: 1–60 seconds; total audit budget: 1–600 seconds.
- Manifest: 1 MB; one file: 1 MB; one input tree: 10 MB and 256 files; total declared input: 40 MB.
- Stored console output: at most 256,000 bytes per run. Oversized output produces an inconclusive outcome.

The caps bound ordinary local work. They do not sandbox code running with the current user's privileges.

## Decision mapping

The suite's `required_test_ids` are exact identities of the form `test_module::test_function`. A full successful JUnit inventory plus pytest exit 0 maps to `ACCEPT`. A completed run with the required IDs and ordinary assertion failures plus exit 1 maps to `REJECT`. Missing or empty JUnit, exit/JUnit conflict, skipped/xfail/xpass, missing required IDs, error, timeout, mutation, inconsistent repetitions, a surviving same-group descendant, or an unsupported process-group check map to `INCONCLUSIVE`.

See the example manifests in `demo/d1-dedupe/` and `demo/d2-routing/`.
