---
title: "Declared Metric Directions in Langfuse"
description: "Plan for optional direction-aware effect scores on replicate-based benchmark comparisons."
keywords:
  - "langfuse"
  - "benchmark"
  - "metric-direction"
  - "comparison"
---
(langfuse-benchmark-metric-direction-plan)=
# Declared Metric Directions in Langfuse

```{note} Status
Implementation plan. Direction-aware scores are opt-in and derived; the raw
median delta and canonical benchmark records remain unchanged.
```

## Objective

Make a replicated benchmark comparison easier to interpret when metrics have
opposite orientations. The operator may explicitly declare selected metrics as
`maximize` or `minimize`; Langfuse then receives an additional direction-aligned
effect score for those metrics. No direction is inferred from names or values.

## Design and boundaries

- Extend `scripts/langfuse_bench_replicate_compare.py` with repeatable
  `--maximize METRIC` and `--minimize METRIC` options. Metric names use the
  flattened `node_id.metric_name` identity.
- Preserve existing behavior when no direction is declared: emit the same raw
  median-delta and spread scores with the same deterministic identities.
- For a declared metric, keep `delta.median.<metric>` as candidate median minus
  baseline median, and add `effect.<metric>` equal to that delta for `maximize`
  or its negation for `minimize`. Positive effect means only that the candidate
  delta agrees with the operator-declared direction; do not label it a
  statistically significant improvement.
- Reject unknown metric names, invalid direction labels, or any metric declared
  more than once before creating a Langfuse client. Do not require directions
  for every metric.
- Include declarations in the trace output and metadata. Include the direction
  map in deterministic trace/score identity when non-empty, so exports with
  different interpretations cannot collide. Preserve existing IDs when no
  directions are supplied.
- Keep the existing privacy allowlist, local endpoint default, and
  `--allow-remote` guard. Do not modify run records or result catalogs.

## Implementation

1. Add validation and orientation arithmetic to the replicate comparison builder.
2. Add the repeatable CLI flags and pass the explicit direction map into export.
3. Add unit coverage for maximize/minimize effect signs, duplicate/unknown/
   invalid declarations, deterministic identities, and unchanged default output.
4. Update the observability guide and generated LLM indexes.
5. Smoke a synthetic mixed-orientation comparison against local Langfuse Lite;
   confirm trace identity/session through the observations API and verify invalid
   declarations are rejected before export.

## Acceptance criteria

- Without direction flags, raw deltas and existing trace/score identities are
  unchanged and no `effect.*` scores are emitted.
- Explicit maximize/minimize directions produce the expected signed effect
  values while preserving raw deltas.
- Invalid, duplicate, or unknown declarations fail before export; no metric
  direction is inferred.
- Trace/score IDs differ when declarations differ and remain stable for the
  same run cohorts and declarations.
- Privacy, remote-endpoint safeguards, canonical records, and catalog contents
  remain unchanged.

## Execution record

- Added repeatable `--maximize` and `--minimize` options. Explicit declarations
  produce `effect.<metric>` scores while raw median deltas remain unchanged;
  the declarations participate in deterministic trace and score IDs.
- `bench/tests/test_langfuse_bench_run.py`: 15 tests passed, including signed
  effect values, stable IDs, default behavior, and invalid declarations.
- A mixed-orientation synthetic export submitted 12 scores to local Lite.
  Observations API trace
  `5fc91bdc650556eaa150dedf5d93caab` appeared in session
  `bench:langfuse-direction-smoke:mixed-metric-orientation`. Unknown and
  duplicate declarations were rejected before export.
- `moon run docs:check` passed after documentation and generated indexes were
  refreshed. Score read-back was not used; canonical benchmark records remain
  authoritative.
