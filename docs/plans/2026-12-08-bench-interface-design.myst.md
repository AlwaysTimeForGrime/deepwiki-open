---
title: "Bench interface design: one optional MyST report"
description: "Command surface, run lifecycle, report schema, and module disposition for the ADR-0005 output contract."
date: 2026-12-08
keywords:
  - benchmark
  - interface
  - myst
  - context-economy
  - design
status: "Stale"
---

# Bench interface design: one optional MyST report

```{note} Status
Implemented. [ADR 0005](../ADR/0005-benchmark-output-contract.myst.md) is
accepted; this document records the interface design as built. Deferred: the
`compare` command, removal of internal runner persistence, and any optional
tracker.
```

## Goal

Reduce the bench to one execution path and one optional durable output:

```text
inputs → linear stage pipeline → compact summary
                              └→ optional MyST report at --output PATH
```

The interface should make the common repeated run cheap in agent context, make
evidence available on demand, and stop the bench from acting as a results
database, catalog generator, or tracking service.

## Non-goals

- A results hierarchy, generated catalogs, run directories, or `run.json`.
- A required database, tracker, server, or background process.
- A general workflow graph or parallel stage scheduler.
- Automatic Git writes. The caller decides whether a report is committed.
- Replacing the report with a tracker UI. Tracking is a separate, opt-in
  decision.

## Design principles

1. **One execution command.** Retrieval, reranking, purity, and generation are
   stages of one `run`, not separate commands with persisted intermediate runs.
2. **One durable output.** A run writes at most one MyST report, only when the
   caller supplies a path.
3. **Context economy.** The default stdout is one compact line. Full evidence is
   opt-in.
4. **Execution is independent of rendering.** The core returns a result object;
   only the CLI writes files.
5. **Linear composition.** Stages run in order over shared in-memory state. The
   workflow graph is out of scope.
6. **Benchmark meaning is preserved.** Metrics, controls, and comparability are
   not weakened by the interface change.

## Interface at a glance

```text
deepwiki-bench
  init                  Create bench.toml
  doctor                Check environment, configuration, and credentials
  config                Show and validate resolved configuration
  scan                  List discovered source files
  chunks                Build and inspect chunks
  questions validate    Validate and audit a query set
  run                   Execute a linear stage pipeline
  inspect               Inspect a query, chunk, or source span
  completion            Print shell completion
```

Removed from the active surface: `retrieve`, `rerank`, `purity`, `generate`,
`runs`, `report`, and `results`. Their capabilities become `run` stages or
report sections. `compare` is deferred.

## `run` command contract

```text
deepwiki-bench run --repo PATH --questions PATH --stages LIST [options]
```

| Option | Meaning |
| --- | --- |
| `--repo PATH` | Repository root. Also available as a global option. |
| `--questions PATH` | Query set. Required for retrieval stages. |
| `--stages LIST` | Comma-separated stage list, in canonical order. |
| `--provider`, `--model`, `--dimensions` | Embedding provider and model. |
| `--chunker`, `--budget`, `--word-budget`, `--word-overlap` | Chunking. |
| `--top-k`, `--k` | Candidate depth and recall cutoffs. |
| `--stride`, `--max-files` | Corpus scope. Extensions and excludes come from `bench.toml`. |
| `--rerank-model`, `--rerank-top-n` | Reranking stage settings. |
| `--generate-model`, `--generate-modules` | Generation stage settings. |
| `--max-cost USD` | Preflight ceiling; abort before network work. |
| `--dry-run` | Validate and quote cost; no network, no output. |
| `--output PATH` | Write the MyST report exactly here. `-` writes the full report to stdout and suppresses the summary. |
| `--quiet` | Suppress stdout; exit code only. |
| `--json` | Print `{stages, report?}` as compact JSON. |
| `--fail-under METRIC=VALUE` | Exit 1 when a headline metric is below the value. |
| `--yes` | Confirm live network work non-interactively. |

Deferred options: `--recipe`, `--no-cache`, `--rerank-method`, and CLI
`--extensions`/`--exclude` flags. Recipe selection is replaced by `--stages`.

### Stages

A run is a linear stage list supplied with `--stages` (default `retrieve`).
Stages must follow the canonical order `retrieve`, `rerank`, `purity`,
`generate`; subsets are allowed when they keep that order. Recipe files are
deferred.

Stage meanings:

| Stage | Produces | Network |
| --- | --- | --- |
| `retrieve` | Chunks, ranked candidates, recall/MRR, per-query hits | Yes, embeddings |
| `rerank` | Reordered candidates, reranked recall/MRR, delta vs. retrieval | Yes, reranker |
| `purity` | Payload purity and target coverage on ranked hits | No |
| `generate` | Generated sections and citation validity | Yes, model |
| `decider` (deferred) | Pointwise candidate judging and reordering | Yes, model |

`purity` is cheap and offline; it may be included by default in retrieval
recipes, but remains an explicit stage so the report can state exactly what ran.
`decider` is a reranking method and may be folded into `rerank` later; it is not
a v1 CLI stage.

### Default summary

The default stdout surface is one summary line per stage, and nothing else. No
headers, tables, panels, artifact lists, or progress output. Progress and
diagnostics go to stderr.

```text
retrieve | r@5 0.940 [0.904,0.968] | mrr 0.882 | $0.195 | 12.4s
rerank   | r@5 0.960 [0.930,0.980] | mrr 0.898 | +0.020 r@5 | 3.1s
```

When `--output PATH` writes a report, the path is appended to the final line:

```text
rerank   | ... | report C:\reports\codex-rs-retrieval.myst.md
```

Stage-specific metrics are prefixed (`rerank.r@5`) only when two stages expose
the same metric name. `--json` emits `{stages: [...], report?: PATH}`; it never
includes per-query or report detail. `--quiet` suppresses the summary.
`--output -` writes the full report to stdout and suppresses the summary.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Run succeeded and any `--fail-under` gates passed |
| `1` | A gate failed |
| `2` | Usage or configuration error |
| `3` | Cost ceiling, consent, or credentials |
| `4` | Provider or runtime failure |

A failed run writes no report unless the caller explicitly asked for one and
the failure occurred after enough evidence existed; v1 keeps this simple:
failure means no report, diagnostics on stderr.

## Output contract

### Default: no file

A run with no `--output` writes no files. Caches are execution state, not
outputs. Logs go to stderr, not to a run directory.

### Stdout

- Default: one summary line per stage.
- `--quiet`: no stdout.
- `--json`: the same summary as compact JSON.
- `--output PATH`: the file is written; stdout remains the per-stage summary.
- `--output -`: the full report is written to stdout; the summary is suppressed.
- `--quiet` with `--output -`, and `--json` with `--output -`, are usage errors:
  one asks for no stdout, the other for a summary encoding; the full report is a
  third surface.
- No headers, tables, panels, artifact lists, or per-query rows appear on stdout
  unless the full report was explicitly requested with `--output`.

### `--output PATH`

The CLI writes exactly one MyST Markdown file at `PATH`. The path is resolved
relative to the caller's working directory; the bench does not add a default
directory or filename. Parent directories are created. The file is written
atomically (temporary file, then replace). Existing files are overwritten only
when the caller asked for that path; `--no-overwrite` may be added later if the
default proves unsafe.

### Report schema

Front matter carries identity:

```yaml
---
title: "Benchmark report: codex-rs / retrieve,rerank"
description: "Recall, MRR, purity, and provenance for one benchmark run."
date: "2026-12-08T22:10:00Z"
run_id: "20261208T2210Z"
repo: "codex-rs"
revision: "f67868d050"
dirty: false
stages: ["retrieve", "rerank"]
provider: "voyage-context"
model: "voyage-context-4"
chunker: "cast"
budget: 1400
queries: 100
schema_version: 1
---
```

Body sections:

1. **Summary** — headline metrics and intervals in one table.
2. **Configuration** — resolved inputs: corpus scope, chunker, budgets, provider,
   model, cutoffs, stage list.
3. **Provenance** — repository path and revision, dirty state, tool versions,
   timestamps, usage and cost.
4. **Stage results** — one subsection per stage: retrieval metrics, rerank delta,
   purity/coverage, generation citations.
5. **Per-query appendix** — query id, text, target span, rank, hit/miss, and
   per-query metrics.
6. **Limitations** — sample size, confidence intervals, synthetic-query bias,
   corpus scope, and anything the run did not measure.
7. **Machine-readable summary** — one fenced JSON block with schema version,
   metrics, intervals, usage, and stage names. It excludes source text and
   credentials.

The report is self-contained: a reader should not need a database or a run
directory to interpret it. It should also be honest: the limitations section is
generated from the run's actual scope, not omitted.

## Internal seams

```text
RunConfig ──prepare()──▶ PreparedRun ──stages──▶ BenchmarkResult ──render──▶ MyST
```

- `RunConfig`: resolved, validated inputs. Replaces `RunSpec`; drops `out_dir`,
  `report`, and `name`.
- `PreparedRun`: files, chunks, queries, query digest.
- `BenchmarkResult`: config, provenance, stage results, ranked results, usage.
  It has no `run_dir`.
- `Stage`: `name` plus `run(state) -> StageResult`, run in list order.
- `render_myst(result) -> str`: pure rendering; no file I/O.
- The CLI owns the only write: `write_report(path, text)`.

This keeps the core testable without temporary directories and prevents
rendering from becoming a hidden persistence layer.

## Cache and workspace

- Embeddings, rerank responses, and other expensive results may be cached under
  a user cache directory (default outside the repository), keyed by content and
  configuration.
- A stage that needs scratch files uses a temporary directory that is removed
  after the run.
- Caches are never part of the output contract and never required for a report
  to be valid.
- `--no-cache` forces a fresh run; cache hits are noted in provenance when they
  affect cost or timing.

## Module disposition

Approximate line counts are from the current checkout and are used only to show
relative weight.

### Keep

| Module | Lines | Role |
| --- | ---: | --- |
| `source.py`, `corpus.py`, `chunking.py`, `ast.py` | 489 | Source discovery and chunking |
| `queries.py`, `models.py` | 157 | Query sets and typed domain models |
| `config.py` | 88 | Resolve and validate run configuration |
| `cost.py` | 193 | Preflight cost ceiling |
| `provenance.py` | 175 | Revision, environment, and input identity |
| `stats.py`, `metrics.py`, `ir_metrics.py`, `ranking.py` | 160 | Metrics and intervals |
| `providers/` | 616 | Embedding and rerank transports |
| `evaluators/` | 479 | Retrieval, purity, generation, relationships |
| `runners/` | 2,004 | Retrieval, rerank, generate, decider |
| `test_retrieval.py` | 105 | Lexical baseline arm |
| `reporting.py` | 73 | Canonical JSON for the machine-readable block |
| `logging_setup.py`, `retry.py`, `cache.py` | 165 | Diagnostics, retries, cache |
| `inspection.py` | 381 | Simplify to query/chunk/source inspection |

### Simplify or replace

| Module | Lines | Change |
| --- | ---: | --- |
| `runio.py` | 262 | Replace run-directory I/O with report writing and temp workspace |
| `recipes.py` | 477 | Replace workflow compilation with a linear stage list |
| `workflow*.py` | 1,279 | Remove the graph kernel; a small pipeline runner replaces it |
| `cli.py` | 638 | Reduce wiring; one command tree, fewer shared helpers |
| `cli_retrieve.py` | 262 | Become `cli_run.py` with the `run` contract |
| `cli_render.py` | 219 | Keep only the compact summary renderer |
| `promotion_gate.py` | 216 | Keep as a library; no CLI surface in v1 |

### Remove

| Module | Lines | Reason |
| --- | ---: | --- |
| `results.py`, `results_*` | 855 | File hierarchy is superseded by ADR 0005 |
| `langfuse_export.py` | 941 | Observability transport is out of scope |
| `cache_compat.py`, `legacy.py` | 281 | Old artifact shapes are no longer a contract |
| `cli_results.py`, `cli_runs.py`, `cli_report.py` | 414 | No results catalog, run browser, or HTML report |
| `cli_evaluation.py`, `cli_postprocess.py`, `cli_recipe.py` | 773 | Commands collapse into `run` stages |

### Tests

Keep and update the core tests: config, corpus, chunking, queries, metrics,
retrieval, rerank, generate, purity, cost, inspection, docs hygiene. Remove the
tests tied to the retired surfaces: `test_results.py`,
`test_langfuse_bench_run.py`, `test_langfuse_promotion_gate.py`,
`test_workflow.py`, `test_recipes.py`, `test_legacy_wrappers.py`, and
`test_cache_compat.py`. Add tests for:

- default run writes no files;
- `--output` writes exactly one MyST file at the requested path;
- `--output -` behavior;
- `--quiet` and `--json` summaries;
- report schema and machine-readable block;
- linear stage order and failure propagation;
- cache reuse and `--no-cache`;
- no writes outside the requested path.

The target is roughly half the current code and tests, with the retrieval
pipeline and its meaning preserved.

## Migration plan

1. **Add the seam.** Introduce `RunConfig`, `BenchmarkResult`, `render_myst`, and
   `--output` while keeping the current runner. Verify the report against an
   existing run.
2. **Collapse execution.** Make `run` execute a linear stage list. Port
   retrieval, rerank, purity, and generation in that order. Keep the old
   commands as thin aliases for one release if needed.
3. **Remove persistence.** Delete run directories, manifests, catalogs, and the
   results command group. Point caches at the user cache directory.
4. **Remove the retired surfaces.** Delete the observability exporter, workflow
   graph, legacy readers, and their tests. Regenerate documentation.
5. **Optional tracking.** A local tracker may be added later as an opt-in sink.
   It must not change the output contract and needs separate approval.

## Acceptance criteria

- A default run writes no files and prints one summary line per stage.
- `--output PATH` writes one valid MyST report at exactly that path.
- `--output -` writes the full report to stdout and suppresses the summary.
- No other stdout detail is available without `--output`.
- The report contains provenance, configuration, stage metrics, per-query
  evidence, limitations, and a machine-readable block.
- A failed run does not write a report.
- No command creates a results hierarchy, catalog, or run directory.
- The retrieval metrics and controls match the current implementation on the
  same inputs.
- The core can be tested without a temporary run directory.

## Resolved decisions

- `--output` overwrites an existing file atomically; `--no-overwrite` is not
  part of v1.
- `--json` emits `{stages: [...], report?: PATH}`.
- The default stage list is `retrieve`; other subsets are explicit.
- `compare` is deferred.
- Caches and the temporary workspace are internal execution state; there is no
  default durable cache path.
