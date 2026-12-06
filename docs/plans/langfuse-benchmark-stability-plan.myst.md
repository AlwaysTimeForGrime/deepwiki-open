---
title: "Benchmark Repeatability in Langfuse"
description: "Plan for summarizing repeated benchmark-run variability in Langfuse without changing canonical results."
keywords:
  - "langfuse"
  - "benchmark"
  - "repeatability"
  - "evaluation"
---
(langfuse-benchmark-stability-plan)=
# Benchmark Repeatability in Langfuse

```{note} Status
Implementation plan. Repeatability summaries are descriptive views; canonical
benchmark run records and metric semantics remain unchanged.
```

## Objective

Make run-to-run variability visible alongside existing Langfuse run and
pairwise-comparison traces. A researcher can submit two or more repeated runs
of one variant and inspect per-metric median, median absolute deviation (MAD),
and range. This helps distinguish a potentially meaningful variant difference
from noisy measurements without declaring statistical significance or metric
direction.

## Design and boundaries

- Accept two or more canonical `RunRecord` JSON files.
- Require one repository, campaign, experiment, and variant; distinct run IDs;
  and identical flattened node-metric identities. Reject incompatible inputs
  before contacting Langfuse.
- Treat the input records as unordered replicates. Sort run IDs when deriving
  trace and score IDs so reordering CLI paths does not create duplicate
  summaries.
- Emit one `deepwiki-benchmark-stability` trace in the existing
  `bench:<campaign>:<experiment>` session. Emit numeric
  `stability.median.<metric>`, `stability.mad.<metric>`, and
  `stability.range.<metric>` scores per metric. The trace output includes the
  same aggregate values, replicate count, and run IDs.
- Define MAD as the median of absolute deviations from the median; range as
  maximum minus minimum. These are descriptive statistics, not confidence
  intervals or significance tests. Do not label a metric better or worse.
- Preserve the benchmark export privacy boundary. Do not send repository
  names/paths, per-query records, source/generated text, artifacts, digests,
  usage/cost, arbitrary recipe configuration, or notes. Only run IDs, bounded
  campaign/experiment/variant labels, metric names, and aggregate numeric
  summaries leave the process.
- Use the optional `observability` extra, the existing loopback default, and
  `--allow-remote` guard. Never rewrite source runs or the result catalog.

## Implementation

1. Add a stability-summary builder and Langfuse exporter to
   `deepwiki_bench.langfuse_export`, reusing canonical run parsing, metric
   flattening, endpoint safety, and existing SDK conventions.
2. Add `scripts/langfuse_bench_stability.py` with a CLI for two or more run
   paths and optional `--allow-remote`.
3. Add focused unit coverage for arithmetic, deterministic IDs independent of
   path order, privacy allowlisting, and pre-export rejection of incompatible
   records or non-finite summaries.
4. Document the command, aggregation definitions, interpretation limits, and
   endpoint-safety flag; regenerate the LLM documentation indexes.
5. Smoke compatible synthetic replicates against local Langfuse Lite and
   exercise incompatible inputs locally. Treat SDK flush success as submission,
   not score read-back; Lite may not implement the score-read API.

## Acceptance criteria

- Fewer than two runs, duplicate run IDs, or differences in repository,
  campaign, experiment, variant, or metric schema fail before any Langfuse call.
- Compatible replicate sets produce exact median/MAD/range values and stable
  trace/score identities regardless of input ordering.
- The trace stays in the source experiment session and contains only the stated
  allowlist; metric direction and statistical significance are not inferred.
- The source `run.json` files and generated benchmark result catalog remain
  unchanged.

## Execution record

- Added `scripts/langfuse_bench_stability.py` and deterministic per-metric
  median, MAD, and range score export. Unit coverage checks the arithmetic,
  privacy allowlist, order-independent identities, incompatible records, and
  non-finite summaries.
- `bench/tests/test_langfuse_bench_run.py`: 10 tests passed.
- `moon run docs:check`: passed, including strict MyST/link validation,
  generated-document freshness, and documentation hygiene.
- A three-replicate synthetic export flushed to local Langfuse Lite as trace
  `ce8f85705fdb5ae08685ad909f20dfc3`. The observations API returned the
  `deepwiki-benchmark-stability` observation in session
  `bench:langfuse-stability-final:repeatability`. A one-run CLI input was
  rejected before export. As planned, the score read API was not used as
  verification; canonical run records remain authoritative.
