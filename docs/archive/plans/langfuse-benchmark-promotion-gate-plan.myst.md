---
title: "Policy-Driven Benchmark Promotion Gate in Langfuse"
description: "Plan for turning replicate confidence intervals into a strict, auditable, CI-ready benchmark decision."
keywords:
  - "langfuse"
  - "benchmark"
  - "promotion-gate"
  - "policy"
  - "confidence-interval"
---
(langfuse-benchmark-promotion-gate-plan)=
# Policy-Driven Benchmark Promotion Gate in Langfuse

```{note} Status
Implementation plan. Gate statuses are explicit policy outcomes over descriptive
bootstrap intervals, not statistical significance claims.
```

## Objective

Turn the existing replicated comparison, question-set comparability check, and
deterministic bootstrap intervals into one reproducible release decision. A
versioned local JSON policy declares the metric directions, required minimum
effect, maximum tolerated regression, and bootstrap configuration. The command
exports the decision to Langfuse and returns a machine-usable CI exit code.

## Policy contract

```json
{
  "schema_version": 1,
  "bootstrap": {"samples": 10000, "confidence_level": 0.95},
  "metrics": {
    "retrieve.recall@5": {
      "direction": "maximize",
      "minimum_improvement": 0.01,
      "maximum_regression": 0.0
    },
    "rank.mrr": {
      "direction": "maximize",
      "minimum_improvement": 0.0,
      "maximum_regression": 0.01
    }
  }
}
```

- Require exact root/rule keys, schema version 1, unique JSON keys, finite
  nonnegative thresholds, valid bootstrap settings, and an exact metric-set
  match. Reject typos, duplicates, missing metrics, and extra metrics before
  any Langfuse client is created.
- The policy owns metric directions and bootstrap settings. With a policy,
  require every run to have the same non-empty question digest; reject separate
  CLI direction/bootstrap overrides.
- Orient each metric's confidence interval so positive values mean better in
  the declared direction. `PASS` when the lower bound is at least
  `minimum_improvement`; `FAIL` when the upper bound is below
  `-maximum_regression`; otherwise `INCONCLUSIVE`.
- Overall decision: any `FAIL` wins; else any `INCONCLUSIVE` yields
  `INCONCLUSIVE`; otherwise `PASS`.
- Export per-metric and overall CATEGORICAL Langfuse scores plus thresholds,
  effects, and statuses on the comparison observation. Include the canonical
  policy SHA-256 in metadata and deterministic identity; do not export the
  policy path, question digest, or individual run values.
- CI exit codes: `0` for `PASS`, `1` for `FAIL`, `3` for `INCONCLUSIVE`;
  usage/policy errors remain argparse errors. A non-pass decision is still
  flushed to Langfuse before the command returns.
- Keep the existing comparison path unchanged without `--gate-policy`.
  Bootstrap intervals remain exploratory estimates under independent sampling;
  gate decisions reflect the operator's policy and are not hypothesis tests or
  guarantees of coverage.

## Implementation

1. Add a strict policy parser/evaluator in a small dependency-free module.
2. Integrate validated policy directions/bootstrap inputs, interval-based
   decisions, configuration-aware IDs, CATEGORICAL scores, trace output, and
   CI exit codes into replicated comparison.
3. Add schema, threshold, metric-coverage, decision-matrix, identity, score, and
   command exit-code tests.
4. Document the policy schema, exit-code contract, privacy boundary, and
   uncertainty caveats; regenerate LLM indexes.
5. Use the restarted local Lite service to run PASS, FAIL, and INCONCLUSIVE
   policies; inspect categorical scores and trace output using Lite's local
   readback CLI.

## Acceptance criteria

- Duplicate/unknown/missing policy fields, metrics, and invalid thresholds fail
  before client setup; question-set mismatches cannot enter a gate.
- Threshold boundaries and aggregate precedence produce the specified statuses.
- Policy changes deterministically change trace and score IDs; path ordering does
  not change outcomes.
- Langfuse stores one CATEGORICAL score per metric plus the overall decision;
  metric intervals and policy provenance are inspectable on the trace.
- CLI exit codes match PASS/FAIL/INCONCLUSIVE and results are flushed first.
- Without a policy, existing comparison output/IDs remain unchanged. Focused
  tests, docs checks, and live Lite PASS/FAIL/INCONCLUSIVE smoke all pass.
