---
title: "Operating Langfuse Observability"
description: "How to capture repository command traces, export metrics, compare variants, and summarize repeatability in Langfuse Lite."
keywords:
  - "langfuse"
  - "observability"
  - "benchmark"
  - "operations"
---
(langfuse-observability)=
# Operating Langfuse Observability

This guide covers the repository's five opt-in Langfuse tools:

- `scripts/langfuse_task_trace.py` records metadata-only timings for a local
  command.
- `scripts/langfuse_bench_run.py` exports aggregate metrics from a published
  benchmark `run.json` as Langfuse scores.
- `scripts/langfuse_bench_compare.py` emits comparison traces with numeric
  candidate-minus-baseline scores.
- `scripts/langfuse_bench_stability.py` summarizes repeated runs of one
  benchmark variant with median, median absolute deviation, and range.
- `scripts/langfuse_bench_replicate_compare.py` compares two variants using
  replicate medians and within-variant spread.

All five use the optional, locked `observability` extra from the `bench/` `uv`
project. None instruments API traffic or replaces file-backed benchmark
records.

## Capture a repository command trace

Run a command through the task tracer:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_task_trace.py --task-id docs-check-2026-12-06 --task-category docs-only --phase verify -- moon run root:docs
```

Arguments before `--` describe the trace; everything after `--` is the command
to execute. Child-process output remains in the terminal, not in Langfuse.
Choose a non-identifying `--task-id` (1–64 letters, digits, hyphens, or
underscores); use the same ID to group related invocations in a Langfuse
session. Omit it to get a fresh ID per invocation.

Allowed task categories: `api-change`, `docs-only`, `repository-tool`,
`benchmark`, and `mixed-remediation`. Allowed phases: `map`, `implement`,
`verify`, and `openwiki-refresh`.

Each invocation produces a root `measure-repository-command` span and a nested
`run-local-command` tool observation. The trace contains only bounded category
and phase labels, start time, monotonic duration, tool class, exit code, and
outcome. It does not include command text or arguments, stdin, stdout/stderr,
source, prompts, tokens, or application credentials. After flushing, the tracer
prints the trace ID so the exact invocation is easy to locate in the viewer.

## Export benchmark metrics

Export a published canonical run record. The default results hierarchy stores
it at:

```text
docs/bench-results/<repo>/<campaign>/<experiment>/<variant>/runs/<run_id>/run.json
```

For example:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_run.py docs/bench-results/my-repo/retrieval-study/ranker-comparison/ranker-b/runs/2026-12-06T1640Z/run.json
```

The exporter validates the record as a `RunRecord`, reads no referenced
artifacts, and sends one `deepwiki-benchmark-run` trace plus one numeric score
per node metric. Score names are `<node_id>.<metric_name>` (for example,
`retrieve.recall@5`). Runs sharing a campaign and experiment share a Langfuse
session; each trace carries its variant label. Trace and score IDs are derived
from the run/metric identity, so repeated exports address the same identities.

The export allowlist is run ID, campaign/experiment/variant labels, optional
recipe name, benchmark revision, file/query counts, node metric names, and
numeric aggregate values. It excludes repository identity/path, query-level
records, source or generated text, artifacts, digests, usage/cost, arbitrary
recipe configuration, and free-text notes. The exporter never edits
`run.json`, its source artifacts, or generated result indexes.

## Compare benchmark runs

Compare two published runs from the same repository, campaign, and experiment.
Their metric names must match exactly; incompatible runs are rejected before
anything is sent to Langfuse.

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_compare.py docs/bench-results/my-repo/retrieval-study/ranker-comparison/ranker-a/runs/2026-12-06T1640Z/run.json docs/bench-results/my-repo/retrieval-study/ranker-comparison/ranker-b/runs/2026-12-06T1700Z/run.json
```

The comparison is attached to the same `bench:<campaign>:<experiment>` session
as the source run traces. It adds a `deepwiki-benchmark-comparison` trace and
numeric scores named `delta.<node_id>.<metric_name>`. Delta is always
`candidate - baseline`; a positive delta is not automatically labeled an
improvement because metric direction depends on the experiment. The trace
output includes both run values and each computed delta. Source run files are
read-only.

## Summarize repeated benchmark runs

For a descriptive view of run-to-run variability, supply at least two canonical
`run.json` records from the same repository, campaign, experiment, and variant.
Their metric names must match exactly; the command rejects incompatible inputs
before exporting anything.

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_stability.py docs/bench-results/my-repo/retrieval-study/ranker-comparison/ranker-b/runs/repeat-1/run.json docs/bench-results/my-repo/retrieval-study/ranker-comparison/ranker-b/runs/repeat-2/run.json docs/bench-results/my-repo/retrieval-study/ranker-comparison/ranker-b/runs/repeat-3/run.json
```

The tool emits a `deepwiki-benchmark-stability` trace in the existing
`bench:<campaign>:<experiment>` session, with numeric scores named
`stability.median.<node_id>.<metric_name>`,
`stability.mad.<node_id>.<metric_name>`, and
`stability.range.<node_id>.<metric_name>`. MAD is the median absolute deviation
from the median; range is maximum minus minimum. These are descriptive
summaries, not confidence intervals or significance tests, and they do not
determine whether a metric is better or worse. Source run files remain
read-only.

The exporter sends only run IDs, campaign/experiment/variant labels, metric
names, and aggregate values. It excludes repository identity/path, individual
query records, source/generated text, artifacts, digests, usage/cost, recipe
configuration, and free-text notes.

For a remote Langfuse project, pass `--allow-remote` before the run paths:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_stability.py --allow-remote replicate-1/run.json replicate-2/run.json
```

As with pairwise comparisons, metric direction is experiment-specific. Interpret
the stability scores as measurement spread, not automatic quality judgments.

(langfuse-replicate-comparison)=
## Compare replicated benchmark cohorts

Use repeated runs for both baseline and candidate variants when one run per
variant could overstate noise as a change. Each cohort needs at least two runs;
all runs must share a repository, campaign, experiment, and metric schema, and
the cohorts must use distinct variants. These structural incompatibilities are
rejected before Langfuse receives data.
Every comparison also reports a question-set status derived locally from
`RunRecord.input.questions_digest`: `matched`, `mismatch`, or `unverified`.
The digest itself is never sent to Langfuse. Default mode reports the status
without blocking export; `--require-matched-questions` fails locally unless
every baseline and candidate run has the same non-empty digest:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_replicate_compare.py --require-matched-questions --baseline baseline/repeat-1/run.json baseline/repeat-2/run.json --candidate candidate/repeat-1/run.json candidate/repeat-2/run.json
```

This checks question-file identity, not repository contents, benchmark
configuration, or statistical significance.

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_replicate_compare.py --baseline baseline/repeat-1/run.json baseline/repeat-2/run.json --candidate candidate/repeat-1/run.json candidate/repeat-2/run.json
```

Metric directions are not inferred. To add direction-aligned effect scores,
declare only the metric orientations you know using flattened metric names:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_replicate_compare.py --maximize retrieve.recall@5 --minimize rank.mrr --baseline baseline/repeat-1/run.json baseline/repeat-2/run.json --candidate candidate/repeat-1/run.json candidate/repeat-2/run.json
```

The raw `delta.median.<metric>` remains candidate minus baseline. Each declared
metric also gets `effect.<metric>`: the raw delta for `maximize`, its negation
for `minimize`. Positive effect means only that the delta agrees with the
operator-declared direction; it is not a significance or quality judgment.
Unknown metrics, duplicate declarations, and unsupported directions are
rejected before export. Direction declarations affect trace and score IDs.

Optional uncertainty intervals use a deterministic independent percentile
bootstrap. Enable them with `--bootstrap-samples` (100–50,000 draws); set
`--confidence-level` between 0 and 1, defaulting to 0.95:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_replicate_compare.py --maximize retrieve.recall@5 --minimize rank.mrr --bootstrap-samples 10000 --confidence-level 0.95 --baseline baseline/repeat-1/run.json baseline/repeat-2/run.json --candidate candidate/repeat-1/run.json candidate/repeat-2/run.json
```

Each draw resamples baseline and candidate independently at their original
replicate counts, then calculates candidate median minus baseline median. The
result adds `delta.median.ci_lower.<metric>` and
`delta.median.ci_upper.<metric>` scores. Declared directions add
`effect.ci_lower.<metric>` and `effect.ci_upper.<metric>`; minimize reverses and
swaps the raw interval bounds.

The trace/score identity includes sorted cohort run IDs, declared directions,
and bootstrap configuration. Each metric's seed derives from cohort IDs, metric
name, and bootstrap configuration; path order and direction declarations do not
change the raw interval. The seed and per-run values are not exported.
Bootstrap is disabled by default; disabled comparisons keep their existing
trace and score IDs.

These percentile intervals are exploratory estimates under an independent,
identically sampled replicate assumption—not hypothesis tests, significance
labels, or coverage guarantees. Small cohorts can yield unstable or coarse
intervals; use more replicates for stronger evidence. The optional policy gate
below treats the intervals only as inputs to an explicit operator policy; it
does not turn them into statistical proof.

(langfuse-replicate-promotion-gate)=
### Policy-driven promotion gate

For a reproducible CI decision, pass a versioned JSON policy to
`--gate-policy`. It must declare every metric present in both cohorts, each
metric's `maximize`/`minimize` direction, the required minimum improvement, the
maximum tolerated regression, and its bootstrap settings:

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

Thresholds are finite, nonnegative, and in the metric's native units after
direction alignment. The policy is strict: duplicate/unknown keys, unsupported
versions, missing or extra metrics, and invalid bootstrap settings are rejected
before Langfuse client setup. Policy directions and bootstrap values replace
the matching CLI options; do not combine `--gate-policy` with `--maximize`,
`--minimize`, `--bootstrap-samples`, or `--confidence-level`.

The gate requires every run to record the same non-empty question-set digest.
The digest is checked locally and is never exported. A per-metric decision is:

- `PASS` when the direction-aligned interval's lower bound is at least
  `minimum_improvement`.
- `FAIL` when its upper bound is strictly below `-maximum_regression`.
- `INCONCLUSIVE` otherwise, including equality at the regression boundary.

Overall `FAIL` takes precedence; otherwise any `INCONCLUSIVE` makes the result
inconclusive, and only all-pass metrics yield `PASS`. For example:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_replicate_compare.py --gate-policy bench/promotion-policy.json --baseline baseline/repeat-1/run.json baseline/repeat-2/run.json --candidate candidate/repeat-1/run.json candidate/repeat-2/run.json
```

The command exports one CATEGORICAL score per metric as
`gate.metric.<metric>` and an overall `gate.overall` score, each valued
`PASS`, `FAIL`, or `INCONCLUSIVE`. The trace output includes the policy hash,
thresholds, direction-aligned interval bounds, and decisions. Exit codes are
`0` for pass, `1` for fail, and `3` for inconclusive; malformed input remains
an argparse error. The comparison and scores are flushed before a nonzero gate
status is returned. Without `--gate-policy`, existing comparison behavior and
identity remain unchanged.

These are policy outcomes based on exploratory bootstrap intervals, not
hypothesis tests, formal release guarantees, or adjustments for multiple
comparisons or metric dependence. Choose thresholds and replicate counts for
the experiment; do not interpret `PASS` as proof that a candidate is better.

The comparison creates a `deepwiki-benchmark-replicate-comparison` trace in the
shared experiment session. For every metric, numeric scores report
`delta.median.<metric>` (candidate median minus baseline median), plus
`baseline.mad.<metric>`, `candidate.mad.<metric>`,
`baseline.range.<metric>`, and `candidate.range.<metric>`. MAD is the median
absolute deviation from the cohort median; range is maximum minus minimum.
These are descriptive statistics, not significance tests. A positive raw median
delta does not imply an improvement; metric direction is experiment-specific
unless the operator explicitly declares it. Input order within each cohort does
not affect trace or score identity.

Only campaign/experiment/variant labels, the bounded question-set status,
explicit metric directions, the policy's thresholds and canonical SHA-256,
run IDs, metric names, status labels, and numeric aggregates are exported. The
policy file path, question-set digest, repository identity/path, per-query
records, source or generated text, artifacts, usage/cost, recipe configuration,
and free-text notes remain local. The run files and result catalog are unchanged.

### Endpoint safety

All five tools default to `http://localhost:3000` when no Langfuse endpoint is
configured. For a loopback endpoint they use Lite's placeholder API keys only
when keys are absent; explicitly configured keys/endpoints are preserved.

All four benchmark tools refuse a non-loopback endpoint unless the operator
opts in explicitly:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_run.py --allow-remote path/to/run.json
```

For a pairwise comparison, pass `--allow-remote` before both run paths:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_compare.py --allow-remote baseline/run.json candidate/run.json
```
For a replicated comparison, put `--allow-remote` before the cohort options:

```bash
uv run --project bench --locked --extra observability python scripts/langfuse_bench_replicate_compare.py --allow-remote --baseline baseline/repeat-1/run.json baseline/repeat-2/run.json --candidate candidate/repeat-1/run.json candidate/repeat-2/run.json
```

For repeated-run stability, pass the flag before all run paths as shown above.
Use the same flag-before-options ordering for replicated comparisons.


Use `--allow-remote` only when sending the allowlisted benchmark metadata and
scores to that remote Langfuse project is intended. The command tracer follows
its configured Langfuse endpoint and does not have this additional remote-host
guard; review `LANGFUSE_BASE_URL`/`LANGFUSE_HOST` before running it.

## Inspecting results and troubleshooting

Open the configured Langfuse project (the local Lite viewer is normally at
`http://localhost:3000`) and find traces by name or returned trace ID. For
command traces, inspect the root/child hierarchy, session ID, outcome, and
duration. For benchmark exports, inspect run metadata and numeric scores; use
the campaign/experiment session to compare variants. Inspect baseline/candidate
labels, median deltas, and within-variant spread on replicated comparison
traces; pairwise traces show run-level deltas.

The local Lite instance used during implementation returned HTTP 501 for
`GET /api/public/scores`. Therefore its public API cannot be used to read scores
back for verification; a successful exporter flush is not a substitute for a
score read-back. Keep `run.json` and the generated catalog as the authoritative
benchmark result. If the exporter rejects the endpoint, check for a non-loopback
`LANGFUSE_BASE_URL` or `LANGFUSE_HOST`; either restore loopback or deliberately
pass `--allow-remote`.

Related plans and execution evidence:

- [Local agent task tracing](plans/langfuse-agentic-task-tracing-plan.myst.md)
- [Benchmark score export](plans/langfuse-benchmark-score-export-plan.myst.md)
- [Benchmark run comparison](plans/langfuse-benchmark-delta-plan.myst.md)
- [Benchmark repeatability](plans/langfuse-benchmark-stability-plan.myst.md)
- [Replicated benchmark comparisons](plans/langfuse-benchmark-replicate-comparison-plan.myst.md)
- [Declared metric directions](plans/langfuse-benchmark-metric-direction-plan.myst.md)
- [Question-set comparability](plans/langfuse-benchmark-input-comparability-plan.myst.md)
- [Bootstrap uncertainty for replicated comparisons](plans/langfuse-benchmark-bootstrap-uncertainty-plan.myst.md)
- [Benchmark result hierarchy](ADR/0001-bench-results-hierarchy.myst.md)
