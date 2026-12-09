---
title: "Replicated Benchmark Comparisons in Langfuse"
description: "Plan for comparing two benchmark variants using repeated runs and run-to-run spread summaries."
keywords:
  - "langfuse"
  - "benchmark"
  - "replicates"
  - "comparison"
---
(langfuse-benchmark-replicate-comparison-plan)=
# Replicated Benchmark Comparisons in Langfuse

```{note} Status
Implementation plan. Cohort comparisons are descriptive derived views; canonical
benchmark run records and metric semantics remain unchanged.
```

## Objective

Compare two benchmark variants using repeated runs per variant, rather than
letting one noisy run define the candidate-minus-baseline result. Show each
cohort's median, MAD, and range beside the candidate-minus-baseline median
change. This provides measurement-spread context without making statistical
significance or metric-direction claims.

## Design and boundaries

- Accept at least two `RunRecord` JSON files for each of `--baseline` and
  `--candidate`.
- Within each cohort, require one repository, campaign, experiment, and variant;
  across cohorts, require the same repository, campaign, experiment, and metric
  identities, but different variants. All run IDs must be unique across both
  cohorts. Reject invalid groups before any Langfuse client call.
- Treat paths within a cohort as unordered replicates. Sort run IDs in the
  deterministic trace identity and metadata; keep baseline/candidate role order
  significant.
- Emit one `deepwiki-benchmark-replicate-comparison` trace in the shared
  `bench:<campaign>:<experiment>` session. For each metric, emit numeric scores
  for the median delta (`candidate median - baseline median`), baseline and
  candidate MAD, and baseline and candidate range.
- Include both cohort labels, sorted run IDs/counts, and all five aggregate
  values in the trace. Do not infer metric direction, significance, or whether
  a cohort is an improvement.
- Reuse the existing metric validation, stability summaries, optional Langfuse
  dependency, loopback default, and `--allow-remote` safety guard. Export only
  run IDs, campaign/experiment/variant labels, metric names, and aggregate
  numeric summaries. Exclude repository identity/path, individual query
  records, source/generated text, artifacts, digests, usage/cost, recipe
  configuration, and free-text notes.
- Never modify source `run.json` files or benchmark result indexes.

## Implementation

1. Add a cohort comparison builder, Langfuse exporter, and CLI entry point.
2. Reuse `_stability_data` for each cohort and fail closed on cross-cohort
   incompatibility, repeated IDs, or non-finite median deltas.
3. Add focused tests for median deltas and spread values, stable IDs under
   within-cohort input reordering, privacy allowlisting, and invalid cohort
   schemas.
4. Document usage, score names, interpretation limits, and endpoint safety;
   regenerate LLM documentation indexes.
5. Smoke compatible synthetic cohorts against local Langfuse Lite and verify
   trace identity/session through the observations API. Reject incompatible
   cohorts locally before export; SDK flush is submission evidence, not score
   read-back.

## Acceptance criteria

- Each cohort requires at least two distinct runs of one variant; cross-cohort
  repository/campaign/experiment/metric schemas must match and variants must
  differ.
- Valid cohorts produce deterministic IDs and exact median-delta/MAD/range
  values independent of input path order within each cohort.
- The trace remains in the common experiment session and the export respects the
  allowlist. No significance or quality direction is inferred.
- Source run records and benchmark result catalogs remain unchanged.

## Execution record

- Added deterministic replicate-cohort comparison scores for the median delta
  and each variant's MAD and range. Unit tests cover arithmetic, privacy,
  order-independent identities, invalid cohorts, and non-finite deltas.
- `bench/tests/test_langfuse_bench_run.py`: 13 tests passed.
- A two-run-per-variant synthetic export produced five Langfuse scores. The
  local observations API returned trace
  `09990125458e5138b53cd32ec5d58e4d` in session
  `bench:replicate-compare-smoke:cohort-comparison`. A one-run cohort was
  rejected before export.
- `moon run docs:check` passed after the documentation and generated indexes
  were updated. The SDK score read API remains outside the verification path;
  canonical run records remain authoritative.
