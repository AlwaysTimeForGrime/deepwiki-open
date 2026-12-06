---
title: "Benchmark Run Deltas in Langfuse"
description: "Plan for comparing two canonical benchmark runs with privacy-bounded Langfuse delta scores."
keywords:
  - "langfuse"
  - "benchmark"
  - "comparison"
  - "evaluation"
---
(langfuse-benchmark-delta-plan)=
# Benchmark Run Deltas in Langfuse

```{note} Status
Implementation plan. Comparison traces are a derived view; the canonical run
records and their metric semantics remain unchanged.
```

## Objective

Compare two published benchmark runs from the same repository, campaign, and
experiment, and make candidate-minus-baseline metric deltas inspectable as one
Langfuse trace with numeric scores. The comparison helps researchers locate
which aggregate metrics changed without exporting query text, artifacts, or
repository identity.

## Design and boundaries

- Accept two canonical `RunRecord` JSON files: baseline and candidate.
- Require the same repository name, campaign, and experiment, distinct run IDs,
  and identical flattened node-metric names. Fail rather than silently compare
  unlike result schemas.
- Emit one `deepwiki-benchmark-comparison` trace in the same session as run
  exports (`bench:<campaign>:<experiment>`). Include the two run IDs and variant
  labels, and write one numeric `delta.<node>.<metric>` score per metric.
- Define delta consistently as `candidate - baseline`; do not automatically
  label it a regression or improvement because metric direction is domain- and
  experiment-specific.
- Use deterministic trace and score IDs. Include baseline/candidate values and
  deltas in the trace output for direct inspection; keep the existing records
  canonical.
- Never export repository names/paths, per-query results, source or generated
  text, digests, usage/cost, recipe configuration, or free-text notes. Check the
  repository name locally only to reject cross-repository comparisons.
- Default to loopback Langfuse Lite and require `--allow-remote` for a
  non-loopback endpoint, matching the existing benchmark exporter boundary.

## Implementation

1. Add a CLI taking baseline and candidate `run.json` paths.
2. Validate each file, flatten node metrics, and check the compatibility
   constraints above.
3. Emit a comparison trace and one numeric delta score per metric through the
   existing optional Langfuse dependency.
4. Add focused tests for delta arithmetic, stable IDs, privacy allowlisting, and
   incompatible input rejection; document the command and interpretation.
5. Smoke the comparison using synthetic run records against the live Lite
   service. Inspect the trace metadata/session; note Lite's score-readback
   limitations separately from successful SDK submission.

## Usage

```bash
uv run --project bench --locked --extra observability \
  python scripts/langfuse_bench_compare.py baseline/run.json candidate/run.json
```

## Acceptance criteria

- Incompatible repository/campaign/experiment/run/metric schemas fail before
  Langfuse receives data.
- Compatible runs produce stable score identities with exact candidate-minus-
  baseline deltas and no data beyond the stated allowlist.
- The comparison appears in the same experiment session as its source runs.
- Source `run.json` files and the benchmark result catalog remain unchanged.

