---
title: "Benchmark Run Scores in Langfuse Lite"
description: "Plan and execution record for exploring benchmark run metrics in Langfuse without exporting benchmark inputs or replacing canonical results."
keywords:
  - "langfuse"
  - "benchmark"
  - "evaluation"
  - "observability"
---
(langfuse-benchmark-score-export-plan)=
# Benchmark Run Scores in Langfuse Lite

```{note} Status
Plan and execution record. Benchmark artifacts stay canonical in the file-backed
results hierarchy; Langfuse is an optional comparison and visualization view.
```

## Objective

Let a researcher compare aggregate benchmark metrics across runs in Langfuse,
without sending query text, retrieved chunks, generated answers, source paths, or
raw run artifacts. Each canonical `run.json` becomes one Langfuse trace; each
node metric becomes a numeric Langfuse score attached to that trace. Related
runs share a session keyed by campaign and experiment, while variant labels
remain visible for comparison.

## Repository evidence and scope

- `bench/deepwiki_bench/results_models.py` defines the published `RunRecord`,
  node metric maps, campaign/experiment/variant labels, and local artifact refs.
- `bench/deepwiki_bench/results_publish.py` writes `run.json` as a validated,
  canonical result record. The exporter reads only that file and never mutates
  it or the generated result indexes.
- `bench/pyproject.toml` already offers Langfuse as the optional `observability`
  extra, introduced by the [local task tracing plan](langfuse-agentic-task-tracing-plan.myst.md).
- Langfuse numeric scores and trace metadata can represent aggregate metric
  values without treating benchmark inputs or outputs as LLM observations.

## Hypothesis

A trace per benchmark run, a score per node metric, and campaign/experiment
session grouping make cross-variant and cross-run comparison more discoverable
in Langfuse than isolated command timing traces. This complements rather than
replaces the deterministic benchmark result catalog.

## Data boundary

- Read only the canonical `run.json`; do not open artifacts referenced by it.
- Export run ID, campaign/experiment/variant labels, recipe name (if present),
  benchmark revision, input file/query counts, node metric names, and numeric
  metric values.
- Exclude repository names and paths, source/retrieval/query content, prompts,
  outputs, per-query scores, usage/cost details, digests, free-text notes, and
  arbitrary recipe configuration.
- Default to loopback Langfuse Lite. Require an explicit `--allow-remote` flag
  before sending even this metadata to a non-loopback endpoint.
- Use deterministic trace and score IDs so repeating an export addresses the
  same run/metric identities. Flush before exit and leave the source record
  unchanged.

## Implementation

1. Add an opt-in CLI script accepting a published `run.json` path.
2. Validate it as `RunRecord`, build an explicit metadata allowlist, and emit
   one `deepwiki-benchmark-run` trace plus one numeric score per node metric.
3. Group scores in a Langfuse session by campaign and experiment; include the
   variant as trace metadata. Generate stable IDs from the run ID and metric
   identity.
4. Document the command, local-only default, privacy boundary, and distinction
   between Langfuse views and canonical benchmark results.
5. Test the allowlist, score mapping, stable IDs, and remote-host guard. Smoke
   export a synthetic, content-free run to the live Lite service and inspect the
   resulting trace and score.

## Usage

```bash
uv run --project bench --locked --extra observability \
  python scripts/langfuse_bench_run.py path/to/run.json
```

For a deliberately configured non-loopback Langfuse server, opt in explicitly:

```bash
uv run --project bench --locked --extra observability \
  python scripts/langfuse_bench_run.py --allow-remote path/to/run.json
```

## Acceptance criteria

- A valid run record creates one trace and attaches each node metric as a
  numeric score; repeated exports use stable IDs.
- The trace/session connect runs of one experiment and expose variants for
  comparison.
- Tests prove that repository identity, per-query data, free text, and artifact
  contents are not exported.
- Non-loopback endpoints are refused without `--allow-remote`.
- Export does not alter the canonical run record or results index.

## Execution record

- `langfuse_bench_run.py` validates canonical `RunRecord` data, emits one
  deterministic trace and submits two numeric scores per synthetic run. The
  exporter includes only its allowlisted metadata and scalar metrics.
- Local Lite returned the deterministic trace through
  `/api/public/v2/observations` with the expected
  `bench:langfuse-smoke:metric-visibility` session. The synthetic record
  contained private-path/config sentinels that were excluded from the trace
  metadata.
- `langfuse-lite` returns HTTP 501 for `GET /api/public/scores`; the score
  objects could not be read back through its public API. The SDK flush
  completed without a reported error, but score persistence/display was not
  independently verified through that API.
- No published benchmark run was available locally; the live smoke used a
  synthetic, content-free record and did not modify the canonical results
  hierarchy.

- Focused exporter and benchmark-result tests passed: 14 tests. Ruff passed for
  the exporter, test, and CLI entry point.
- `moon run root:docs` passed: generated-doc checks, 19 documentation-hygiene
  tests, and a strict MyST build of 25 pages.
