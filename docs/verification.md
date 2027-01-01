# Independent verification — AcceptanceLens v0.1.2

**Decision dated 2027-01-01:** ACCEPTED for bounded local portfolio use, not certification for production security or universal correctness. All corrective gates C00–C10 passed within that scope. This summary describes the accepted frozen candidate; the public distribution is a curated documentation/showcase copy, not a newly accepted engine version.

## Reproduced evidence

| Check | Independent result |
|---|---|
| Runtime | Debian 13.3 x86_64 / CPython 3.12.16 / pytest 9.2.0 |
| Exact dependency provisioning | Offline, using the bundled reviewed runtime and hash-locked local wheels |
| Product tests | 61/61 passed (38.10 s in the review environment) |
| D1 event deduplication | 32/32 subprocesses; 8 cases, 2 suites, 2 repetitions |
| D2 routing | 10/10 subprocesses; 5 cases, 1 suite, 2 repetitions |
| Customer starter | 8/8 subprocesses; 4 cases, 1 suite, 2 repetitions |
| Independent reconciliation | 50 raw runs; 250 evidence file hashes; all 3 frozen case snapshots matched |
| Reproduction receipt | `REVIEWER_OFFLINE_RUN_PASS` |

## Measured outcomes

| Case set | False accepts | False rejects | Unresolved |
|---|---:|---:|---:|
| D1 original suite | 1/5 invalid cases | 2/3 valid cases | 0 |
| D1 revised suite | 0/5 | 0/3 | 0 |
| D2 | 0/3 | 0/2 | 0 |
| Customer starter (string domain) | 0/2 | 0/2 | 0 |

The counts are for distinct labeled cases per suite, not for all subprocess repetitions. These demonstrations are authored; the previously disclosed independent counterexamples are regression cases, not hidden holdout evidence.

## Reliability and evidence controls

- N01: post-leader process-group survivors were detected in three direct reviewer probes; no delayed marker was created. Cleanup was attempted, but definitive cleanup confirmation was unavailable in that host; uncertainty was retained as an inconclusive outcome. This is not hostile-process containment.
- N02: the reviewer changed a case label and recomputed summaries while retaining the raw evidence. The report was rejected with `Case snapshot does not match result identity.` Complete-bundle rewriting remains outside the authentication provided by unkeyed hashes; retain a detached trusted anchor.
- Presentation: six actual Chromium 144 renders of the frozen reports and local README preview (desktop 1440 px/mobile 390 px) were checked, with no horizontal overflow, page errors or failed image loads observed. Direct `file://` navigation was blocked, so the browser rendered authorized HTML directly. GitHub's live renderer and link navigation were not part of that review. The screenshots in this repository are selected images from that review.

## Frozen provenance

| Artifact | SHA-256 |
|---|---|
| Accepted source archive | `385ba7f703da0e7476e95ba71e3ad3af2471c627b5f7b45aea5f4186feaa0b11` |
| Worker evidence archive | `56c70bf381402acfe8f4fa5a6918c5e1d9674c9ffba2ac088aa671982f1d81a2` |
| Independent acceptance archive | `52442f543f4d13c6f36ba6b5df46c732d16ffab6f625b41c44ab26a2893d456b` |

The independent archive retains the reviewed decision, execution receipts, detached freeze anchor and presentation evidence. The historical originals are preserved privately. These hashes identify the originals, **not** the curated public tree or a future Git commit. The public copy excludes raw environment-bearing evidence and includes a documentation update; use the included demos to regenerate evidence locally. The Mastermind review was a separate AI-assisted execution, not an external certification or signed third-party audit.

## Limitations and release boundary

- The customer starter is reviewed for hashable strings. The original example contract says “every other input,” but one example implementation raises `TypeError` for an unhashable list. Treat the starter as a string-input example. The original frozen contract and manifest are preserved unchanged.
- The product is not a sandbox, does not establish the truth of reviewer labels, and does not certify arbitrary or unseen candidate behavior.
- No labor savings, speed advantage, production security, general accuracy, customer traction or market demand has been demonstrated.
- The independent result applies to the frozen candidate. Public distribution and live GitHub presentation require separate release checks. See [limitations](limitations.md).
