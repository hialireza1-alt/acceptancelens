# Customer Audit Starter

This runnable starter demonstrates a small, reviewed acceptance-suite audit. It uses four plainly labeled implementations and one pytest suite. Replace every example contract, variant, oracle note, requirement ID, and test with material you are authorized to run.

## Use it

1. Copy this directory to a new local folder.
2. Write the behavioral contract and requirement IDs before editing variants.
3. Add independently justified valid and invalid implementations under `variants/`, and record their reasons in `oracles/`.
4. Change the pytest suite so it checks the contract and every required test ID in `manifest.json` matches the collected test identity.
5. Review the manifest and fixture trees. The tool executes them with your account's privileges; do not use unknown or hostile code.
6. Run from the AcceptanceLens project root after installing the locked environment:

```bash
PYTHONPATH=src .venv/bin/python -m acceptancelens audit \
  --spec ./templates/customer-audit/manifest.json \
  --out ./customer-audit-output \
  --trusted-local
```

The output directory must be new. AcceptanceLens keeps per-run command records, console output, JUnit XML, pytest phase facts, results JSON, and offline reports. Labels remain reviewer-supplied; the tool checks consistency and reports observed outcomes.

The sample is intentionally small. It is not a security sandbox, a general completion verifier, or a claim that two valid and two invalid examples represent an unseen population.
