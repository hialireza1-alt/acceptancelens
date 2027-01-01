# Competitive Decision — Pre-build Gate

**Observed:** 2026-12-31. **Decision:** `BUILD_SMALL`. **Confidence:** moderate for the bounded workflow gap; no claim of uniqueness or market validation. The exact pre-build process outputs and JUnit files are in the companion `AcceptanceLens-v0.1.0-evidence.zip` under `prebuild_gate/`.

## Direct observations

| Alternative | Pin/version and license | Observed workflow | Fit and limitation for P01 |
|---|---|---|---|
| pytest plus a manual case loop | pytest 9.2.0, MIT; version installed and executed in the task-local `.venv` | We authored four D1-style variants and suites A/B, ran each in a separate process, wrote JUnit XML, and manually matched eight results against labels. Raw console and JUnit outputs are in the companion evidence ZIP under `prebuild_gate/`. | Strongest lightweight substitute for a developer who accepts ad hoc scripts and manual bookkeeping. The real run showed Suite A accepting `invalid_no_dedupe` and rejecting `valid_ordered_dict`; Suite B accepted both valid variants and rejected both invalid variants. pytest itself reports test execution, not an independently labeled cross-suite audit matrix, frozen task/case provenance, conservative inconclusive cases, or a reusable self-contained evidence report. A small bespoke loop can add those features, so the incremental value is the bounded, reusable workflow and transparent evidence output, not a new testing capability. |
| VerifierBench + Gavel | Repository `DwanZhang-AI/verifier-suite`, main commit `5a56b62f38ee65a38aca1623596bd7a9dabb9d41` (2026-10-22); root license Apache-2.0 with third-party notices | Its fixed VerifierBench corpus contains 222 tasks and 4,993 positive/negative candidates. Gavel generates Harbor verifiers; the one-click suite replays the fixed corpus. V4V screens replay, repeatability, provenance, input-label consistency, trivial baselines and mutation behavior. We inspected the pinned repository README and `verifierbench/REPRODUCE.md`; we did not run third-party code. | The closest conceptual and scientific substitute. It demonstrates that the core idea of checking both valid alternatives and invalid cases is established. It does not expose a lightweight documented route to audit arbitrary customer-owned pytest suites and emit a case-level A/B audit package. Its one-click path requires an API endpoint, Docker Engine 26.x, large disk capacity and broad network access; the current environment has no Docker and about 2.4 GiB free, so execution was blocked by environment and cost constraints. This gate does not claim those needs make the product unique or that Gavel is inferior. |
| mutmut | PyPI 3.10.0, BSD-3-Clause; released 2026-12-02; docs and package metadata reviewed, not installed | Generates Python code mutants and uses test outcomes to report which mutations survive. | Useful reusable source for semantic-negative test ideas and conventional mutation testing. It does not generate valid alternative implementations or, by itself, perform the labeled two-sided suite audit in P01. It is intentionally excluded from the product dependency list. |

## Actual tiny workflow experiment

The task contract and labels were written first in the companion evidence ZIP's `prebuild_gate/ORACLE.md`. We then ran eight separate pytest processes (`4` variants × `2` suites) using Python 3.12.16 and pytest 9.2.0. All commands used `python -m pytest -p no:cacheprovider -q --junitxml <run>/junit.xml`; each subprocess had a fresh working directory. The one-off driver and all console/JUnit outputs are preserved in the evidence archive.

| Variant | Independent label | Suite A observed | Suite B observed |
|---|---|---|---|
| `reference_set_loop` | VALID | ACCEPT (pytest 0) | ACCEPT (pytest 0) |
| `valid_ordered_dict` | VALID | REJECT (pytest 1) | ACCEPT (pytest 0) |
| `invalid_no_dedupe` | INVALID | ACCEPT (pytest 0) | REJECT (pytest 1) |
| `invalid_last_wins` | INVALID | REJECT (pytest 1) | REJECT (pytest 1) |

Suite A therefore exhibits one false rejection and one false acceptance in this designed toy case. Suite B corrects both on the same four labeled variants. This is a constructed demonstration only, not customer evidence or generalization. The suite uses a source-text restriction to show the implementation-specific failure; the no-deduplication case passes because Suite A has no duplicate IDs.

The direct pytest output produced per-run counts and failure traces, but not the expected-label comparison or A/B transition matrix. The operator had to author the case catalog, execute separate processes, and join observed outcomes to independent labels. A custom script can perform those tasks; P01's proposed benefit is packaging that work into a strict, reviewable, repeatable local workflow.

## Name and scope check

Searches for the exact working name `AcceptanceLens` and inspection of the candidate repositories did not reveal an exact-name equivalent in the sources available on 2026-12-31. This is not trademark, legal, or exhaustive market clearance. The generic agent-proof/completion-verification proposition is explicitly out of scope; the product must remain an acceptance-suite audit workbench.

## Gate decision

**BUILD_SMALL** is defensible because the manual baseline requires nontrivial, error-prone cross-run bookkeeping and the closest reusable benchmark/harness is fixed-data/model-generation work rather than a lightweight, customer-owned suite A/B audit. The build is capped at reviewed local fixtures, one or two pytest suites, <=20 cases, reproducible digests, conservative observed decisions and generated evidence. If implementation requires a general plug-in framework, broad sandbox claim, paid service, or unsupported generality to make the workflow useful, stop and report the blocker.

## Sources

- pytest usage and execution: <https://docs.pytest.org/en/stable/how-to/usage.html>
- pytest exit codes: <https://docs.pytest.org/en/stable/reference/exit-codes.html>
- pytest PyPI release and MIT license: <https://pypi.org/project/pytest/>
- VerifierBench project page: <https://verifierbench.github.io/>
- VerifierBench/Gavel repository at pinned commit: <https://github.com/DwanZhang-AI/verifier-suite/tree/5a56b62f38ee65a38aca1623596bd7a9dabb9d41>
- Pinned reproduction guide: <https://github.com/DwanZhang-AI/verifier-suite/blob/5a56b62f38ee65a38aca1623596bd7a9dabb9d41/verifierbench/REPRODUCE.md>
- mutmut PyPI 3.10.0 metadata: <https://pypi.org/project/mutmut/3.10.0/>
- mutmut docs: <https://mutmut.readthedocs.io/en/latest/>
