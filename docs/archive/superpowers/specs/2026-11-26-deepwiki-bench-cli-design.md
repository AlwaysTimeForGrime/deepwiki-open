# DeepWiki Bench CLI — v1 Design

**Status:** Approved contract for implementation  
**Date:** 2026-11-26  
**Worktree:** `C:\Projects\deepwiki-open\.worktrees\deepwiki-open`  
**Binary:** `deepwiki-bench`  
**Tagline:** *measure what retrieval actually finds*

This document is the v1 interface bible. If code and this document disagree, the document wins until a new decision is recorded here.

---

## 1. Purpose

The bench exists to produce trustworthy retrieval and grounding numbers for DeepWiki, from a repository and a query set, without a cache layer and without historical compatibility scaffolding.

v1 is the bench core plus a polished Click/Rich CLI:

- production-compatible corpus discovery, chunking, and source spans;
- live embedding, retrieval, reranking, purity, and generation evaluation;
- typed, immutable run artifacts with a manifest;
- human-readable Rich output and machine-readable JSON/JSONL/CSV;
- one command per job, composed by an explicit recipe.

v1 is **not** the enterprise platform. Prefect, Postgres, Redis/Memurai, MLflow, SQL Server, gRPC, and FastMCP are deferred and are not part of this interface.

## 2. Non-goals

These are deliberately absent from v1. Do not add hidden support for them.

- **No cache.** Nothing reads or writes `scripts/.cache` or any other prior cache. There are no cache commands.
- **No offline mode.** Provider-backed commands always make live calls after an explicit cost preflight.
- **No historical compatibility.** No legacy cache readers, golden fixtures, parity suite, or `--offline` mode.
- **No legacy script wrappers.** The old `scripts/eval_*.py` entry points are not part of this CLI.
- **No stubs.** A command is registered only when it is implemented. Reserved commands do not appear in help.
- **No platform commands.** No Prefect/MLflow/SQL Server/gRPC/MCP commands in v1.

## 2.1 Implementation status (2026-11-27)

Implemented: `init`, `doctor`, `config`, `scan`, `chunks`, `questions`, `retrieve`, `rerank`, `purity`, `generate`, `inspect`, `compare`, `runs list|show|path|delete`, `report`, `completion`.

Partial: `--format jsonl|csv` is reserved and exits 2; only `table` and `json` are implemented. `run <recipe>` is registered for command, stages, and explicit node recipes, including the Pydantic-node workflow kernel. Manifest lifecycle writes `running` at creation for retrieval and workflow runs and marks `cancelled` on Ctrl-C; child runners write running/final/failed but not `cancelled`, and exit code 5 is not emitted. `doctor` checks imports, not full parser/encoding probes. `report.html` has metric cards and per-query results, not CI bars or a chunk viewer. `compare` shows deltas and a direction-aware verdict, not CI-overlap significance. Provider preflight still counts texts rather than batches, though live transports batch requests.

Fixed after the slice-1 review: exit codes 0/1/2/3/4/130 now propagate; gate failures emit one document; contextual embedding vectors are mapped back to chunk indices; retrieval writes a running manifest before provider work; `report --out` writes the requested file; baseline accepts run IDs; purity copies its input artifacts; `corpus.extensions`, `corpus.exclude`, and `corpus.stride` are honored; audit uses word-boundary matches and skips keywords.

Deferred: `questions generate` and any platform commands. `run <recipe>` and the pointwise/packed decider node are implemented.

## 3. Vocabulary

| Term | Meaning |
|---|---|
| **run** | One immutable directory of inputs, configuration, metrics, and artifacts |
| **recipe** | A named composition of stages, defined in `bench.toml` |
| **stage** | One evaluator action: retrieve, rerank, purity, generate |
| **chunk** | A source slice with exact 1-based inclusive line spans |
| **query** | A natural-language question plus a target span |
| **target** | The file and line span a query should retrieve |
| **artifact** | A file written into a run directory |
| **gate** | A user-requested failure condition such as `--fail-under` |

## 4. Architecture boundaries

The CLI is a shell around a render-free core.

```
Click command
  → resolve config
  → build RunSpec
  → runner (typed result, no printing)
  → write run artifacts
  → renderer (Rich, JSON, JSONL, CSV)
```

Rules:

- `deepwiki_bench.runners` and `deepwiki_bench.evaluators` must not import Click, Rich, or loguru.
- The CLI layer owns parsing, prompts, progress, and rendering.
- Providers are injected transports. The core does not create SDK clients directly.
- Live providers are explicit; no provider is invoked during parsing, help, or `--dry-run`.
- Run artifacts are immutable. Reranking and scoring create child runs.
- loguru is the diagnostic logger. Rich is the result renderer.
- `RunSpec` is live-only: it has no `cache_dir`, `offline`, or `live` fields. Any cache/offline behavior in the repository belongs to the legacy scripts, not this CLI.

## 5. Invocation

```
deepwiki-bench [SHARED OPTIONS] <command> [<subcommand>] [ARGS] [OPTIONS]
```

Placement rule in the implemented CLI: context options (`--config`, `--profile`, `--repo`, `--runs-dir`, verbosity/logging) must precede the command; output/consent options (`--json`, `--format`, `--plain`, `--yes`, `--no-input`) are accepted on each command. True anywhere-parsing is a future change, not the current contract. `--version` is root-only.

### 5.1 Shared options

| Option | Type | Default | Environment | Meaning |
|---|---|---|---|---|
| `--config PATH` | path | `./bench.toml` | `DEEPWIKI_BENCH_CONFIG` | Config file |
| `--profile NAME` | text | `default` | `DEEPWIKI_BENCH_PROFILE` | Select `[profiles.*]` |
| `--repo PATH` | path | config | `DEEPWIKI_BENCH_REPO` | Repository root |
| `--runs-dir PATH` | path | `./runs` | `DEEPWIKI_BENCH_RUNS_DIR` | Run artifacts root |
| `--format FMT` | `table\|json\|jsonl\|csv` | `table` on TTY, `json` otherwise | — | Output format |
| `--json` | flag | off | — | Shorthand for `--format json` |
| `--plain` | flag | off | — | ASCII only; no Rich styling or spinners |
| `--color MODE` | `auto\|always\|never` | `auto` | `NO_COLOR` | Color control |
| `--no-color` | flag | off | — | Same as `--color never` |
| `-v, --verbose` | count | 0 | `DEEPWIKI_BENCH_LOG_LEVEL` | `-v` INFO, `-vv` DEBUG, `-vvv` TRACE |
| `-q, --quiet` | flag | off | — | Errors only |
| `--log-file PATH` | path | none | — | Additional log sink |
| `--log-json` | flag | off | — | JSON logs on stderr and file |
| `--yes` | flag | off | `DEEPWIKI_BENCH_YES` | Auto-confirm prompts |
| `--no-input` | flag | off | — | Never prompt; fail if consent is required |
| `--debug` | flag | off | — | Show tracebacks; log level DEBUG |
| `--version` | flag | — | — | Print version and exit |
| `-h, --help` | flag | — | — | Help |

`--json` and `--format` may both be supplied; `--format` wins. `--plain` overrides color and Rich layout.

### 5.2 Precedence

CLI > environment > selected profile > config file > built-in defaults.

Secrets are never read from `bench.toml`; only environment-variable names are configured.

## 6. Output contract

### 6.1 Streams

- **stdout:** human results, JSON, JSONL, CSV. Never progress or logs.
- **stderr:** progress, prompts, loguru output, tracebacks under `--debug`.
- `--json` keeps stdout parseable even when progress is active.
- When stdout is not a TTY, default to `--format json`; when it is a TTY, default to `table`.
- `--plain` disables Rich boxes, colors, and spinners; it does not change the data.
- `NO_COLOR`, `--color never`, and `--no-color` suppress ANSI.
- `--quiet` suppresses progress and non-error logs; the result still prints.

### 6.2 Formats

| Format | Use |
|---|---|
| `table` | Human Rich table on a TTY; plain aligned text otherwise |
| `json` | One JSON object on stdout |
| `jsonl` | One JSON object per record; only for record-producing commands |
| `csv` | RFC 4180, header row, stable column order |

Slice 1 implements `table` and `json`. `jsonl` and `csv` are reserved: every command rejects them with exit 2 until a command-specific implementation lands. Commands that do not produce tabular or record output (`report`, `completion`) also reject `--format` with exit 2.

### 6.3 Success envelope

```json
{
  "schema_version": 1,
  "command": "retrieve",
  "run_id": "20261126T150412Z-retrieval-codex-rs",
  "status": "succeeded",
  "data": {}
}
```

`data` is command-specific. `run_id` is null for commands that do not create a run.

### 6.4 Failure envelope

```json
{
  "schema_version": 1,
  "command": "retrieve",
  "status": "failed",
  "error": {
    "code": "missing_api_key",
    "message": "VOYAGE_API_KEY is not set.",
    "hint": "Set it, or run deepwiki-bench doctor."
  }
}
```

Error codes: `usage_error`, `config_error`, `validation_error`, `missing_api_key`, `cost_exceeded`, `consent_required`, `provider_error`, `partial_run`, `gate_failed`, `cancelled`, `internal_error`.

### 6.5 Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Gate failure (`--fail-under`, `--fail-if-worse`, `--strict` audit) |
| 2 | Usage, config, or dataset validation error |
| 3 | Preflight failure: missing key, cost ceiling, consent required |
| 4 | Provider or runtime failure |
| 5 | Partial run completed |
| 130 | Interrupted |

## 7. Configuration

`bench.toml` is optional. Missing values fall back to defaults.

```toml
[bench]
repo = "../codex-rs"
runs_dir = "runs"

[corpus]
extensions = [".rs"]
exclude = ["target/**", ".git/**"]
stride = 1

[chunking]
strategy = "cast"          # cast | word
budget = 1400              # chars for cast
word_budget = 350
word_overlap = 100

[queries]
path = "questions.json"
k = [1, 5, 10]

[embedding]
provider = "voyage-context"  # openai | voyage | voyage-context
model = "voyage-context-4"
dimensions = 1024

[cost]
max_usd = 5.00

[output]
report = true

[providers.openai]
api_key_env = "OPENAI_API_KEY"

[providers.voyage]
api_key_env = "VOYAGE_API_KEY"

[providers.perplexity]
api_key_env = "PERPLEXITY_API_KEY"

[profiles.ci]
format = "json"
yes = true
max_usd = 20.00

[recipes.retrieval]
command = "retrieve"

[recipes.retrieval.params]
chunker = "cast"
provider = "voyage-context"
model = "voyage-context-4"

[recipes.retrieval-rerank]
command = "rerank"
base = "retrieval"

[recipes.retrieval-purity]
command = "purity"
base = "retrieval"

[recipes.full]
stages = ["retrieval", "rerank", "purity"]
```

Environment variables:

| Variable | Meaning |
|---|---|
| `DEEPWIKI_BENCH_CONFIG` | Config path |
| `DEEPWIKI_BENCH_PROFILE` | Profile name |
| `DEEPWIKI_BENCH_REPO` | Repository root |
| `DEEPWIKI_BENCH_RUNS_DIR` | Runs root |
| `DEEPWIKI_BENCH_LOG_LEVEL` | Default log level |
| `DEEPWIKI_BENCH_YES` | Non-interactive confirmation |
| `OPENAI_API_KEY` | OpenAI key |
| `VOYAGE_API_KEY` | Voyage key |
| `PERPLEXITY_API_KEY` | Perplexity key |
| `NO_COLOR` | Disable ANSI color |

## 8. Commands

### 8.1 `init`

```
deepwiki-bench init [--repo PATH] [--questions PATH]
                    [--template retrieval|full] [--force] [--no-input]
```

Writes a commented `bench.toml`.

| Option | Default | Notes |
|---|---|---|
| `--repo PATH` | prompt | Required with `--no-input` |
| `--questions PATH` | prompt | Optional; may be set later |
| `--template retrieval\|full` | `retrieval` | `full` adds recipe sections |
| `--force` | off | Overwrite an existing file |
| `--no-input` | off | No prompts |

Behavior: validates that the repo exists, previews the resolved configuration, writes the file, and prints the next command. Refuses to overwrite without `--force`.

Output: file path and summary. Exit 0; 2 if the file exists without `--force`; 3 if the repo is invalid.

### 8.2 `doctor`

```
deepwiki-bench doctor [--json]
```

Checks:

- Python version and `deepwiki-bench` version;
- required dependencies;
- `tree-sitter` and `tree-sitter-rust`;
- `tiktoken` encoding availability;
- config parse and semantic validation;
- repo path;
- questions file if configured;
- runs-dir writability;
- presence of `OPENAI_API_KEY`, `VOYAGE_API_KEY`, `PERPLEXITY_API_KEY` (presence only, no network call).

Output columns: check, status (`ok`, `warn`, `fail`), detail, fix command. Exit 0 if no failures; 1 if any `fail`. No network.

### 8.3 `config`

```
deepwiki-bench config show [--sources] [--format FMT]
deepwiki-bench config validate
deepwiki-bench config path
```

- `show`: resolved configuration, secrets redacted; `--sources` adds `default`, `config`, `profile`, `env`, or `cli` per value.
- `validate`: semantic checks; exit 2 on error.
- `path`: prints the resolved config path.

### 8.4 `scan`

```
deepwiki-bench scan [--stride N] [--limit N] [--format FMT]
```

| Option | Default | Notes |
|---|---|---|
| `--stride N` | 1 | Deterministic path-sorted sampling |
| `--limit N` | 10 | Files listed in the sample |

Discovers files with production filters, prints counts by extension, total bytes, and skipped reasons (extension, excluded path, binary, oversized). No writes, no provider calls. Exit 2 on an invalid repo.

### 8.5 `chunks`

```
deepwiki-bench chunks build [--chunker cast|word] [--budget N]
                            [--word-budget N] [--word-overlap N]
                            [--out PATH] [--limit N] [--format FMT]
deepwiki-bench chunks show <path> [--chunker cast|word]
                            [--budget N] [--word-budget N] [--word-overlap N]
                            [--start N] [--end N] [--format FMT]
```

`build` computes chunks in memory and prints chunk count, mean/max size, span coverage, and `--limit` sample chunks (default 5). `--out PATH` writes `chunks.jsonl`; this is an output artifact, not a cache.

`show` renders one source file's chunks with exact line numbers and syntax highlighting. `--start`/`--end` restrict the displayed line range.

No provider calls. Exit 2 on an invalid repo or source path.

### 8.6 `questions`

```
deepwiki-bench questions validate <file> [--format FMT]
deepwiki-bench questions audit <file> [--identifiers auto|none]
                                      [--strict] [--format FMT]
```

`validate`: schema, duplicate queries, positive and ordered spans, and file existence. Exit 2 on any invalid record.

`audit`: identifier leakage against target symbols (`auto` extracts AST identifiers; `none` disables), duplicate queries, and target-span distribution. Exit 0 unless `--strict`, which exits 1 when leakage or duplicates are found.

No provider calls.

### 8.7 `retrieve`

```
deepwiki-bench retrieve --repo PATH --questions PATH
    [--chunker cast|word] [--budget N] [--word-budget N] [--word-overlap N]
    [--provider openai|voyage|voyage-context]
    [--model TEXT] [--dimensions N]
    [--top-k N] [--k N ...] [--stride N]
    [--max-cost FLOAT] [--dry-run] [--yes]
    [--out DIR] [--name TEXT] [--baseline RUN]
    [--fail-under METRIC=VALUE ...] [--no-report] [--explain]
    [--format FMT]
```

| Option | Type | Default |
|---|---|---|
| `--repo PATH` | path | config / env |
| `--questions PATH` | path | config / env |
| `--chunker` | `cast\|word` | `cast` |
| `--budget` | int (chars) | 1400 |
| `--word-budget` | int (words) | 350 |
| `--word-overlap` | int (words) | 100 |
| `--provider` | `openai\|voyage\|voyage-context` | `voyage-context` |
| `--model` | text | provider default |
| `--dimensions` | int | provider default |
| `--top-k` | int | 10 |
| `--k` | int, repeatable | `1,5,10` |
| `--stride` | int | 1 |
| `--max-cost` | float USD | 5.00 |
| `--dry-run` | flag | off |
| `--yes` | flag | off |
| `--out` | path | `runs/` |
| `--name` | text | none |
| `--baseline` | run id or path | none |
| `--fail-under` | `METRIC=VALUE`, repeatable | none |
| `--no-report` | flag | off |
| `--explain` | flag | off |
| `--format` | `table\|json\|jsonl\|csv` | `table` on TTY |

Behavior:

1. Resolve config, validate repo and questions.
2. Discover, load, and chunk the corpus.
3. Estimate requests, input tokens, and upper-bound cost.
4. `--dry-run`: print the plan and estimate; exit 0 without network.
5. Check keys and cost ceiling; exit 3 on missing key or exceeded ceiling.
6. Require consent: interactive prompt on a TTY, or `--yes`; otherwise exit 3.
7. Embed corpus and queries live; retrieve top-k; score metrics.
8. Write the run directory and print the summary.

Results columns:

| Column | Meaning |
|---|---|
| `recall@1` | Strict span overlap in the top 1 |
| `recall@5` | Strict span overlap in the top 5 |
| `recall@10` | Strict span overlap in the top 10 |
| `MRR` | Mean reciprocal rank of the first strict hit |
| `first_line_recall@5` | Target start line contained in a top-5 chunk |

Each metric shows its 95% bootstrap interval. With `--baseline`, a delta column is added. `--explain` prints one-line metric definitions after the table. `--fail-under recall@5=0.75` exits 1 if the gate fails, naming the metric and observed value.

Run artifacts: see section 9. `--no-report` skips `report.html`.

Exit codes: 0 success; 1 gate failure; 2 invalid repo/questions; 3 missing key, cost ceiling, or no consent; 4 provider error; 5 partial; 130 interrupted.

### 8.8 `rerank`

```
deepwiki-bench rerank <run>
    [--provider voyage] [--model rerank-3] [--top-k N]
    [--max-cost FLOAT] [--dry-run] [--yes]
    [--out DIR] [--name TEXT] [--baseline RUN] [--format FMT]
```

Reads a completed retrieval run's ranked candidates, reranks the top `--top-k` (default 20) live, and writes a child run with `parent_run_id` set.

Scores recall/MRR against the parent's query set and shows deltas. Same cost preflight, consent, and exit-code rules as `retrieve`. v1 supports Voyage reranking only.

### 8.9 `purity`

```
deepwiki-bench purity <run>
    [--k N ...] [--tokenizer tiktoken|whitespace]
    [--out DIR] [--name TEXT] [--baseline RUN] [--format FMT]
```

Scores saved ranked chunks against targets. No provider calls and no cost prompt. Writes a child run with:

`line_purity@k`, `token_purity@k`, `spill_rate@k`, `coverage@k`, `hit_line_purity@k`, `hit_token_purity@k`, `hit_spill@k`.

`--tokenizer`: `tiktoken` (cl100k_base) by default; `whitespace` for a dependency-free run. `--k` defaults to `1,5,10`. Exit 0; 2 if the parent run has no ranked results.

### 8.10 `generate`

```
deepwiki-bench generate <run>
    [--provider openai] [--model TEXT] [--modules N]
    [--max-cost FLOAT] [--dry-run] [--yes]
    [--out DIR] [--name TEXT] [--format FMT]
```

Generates documentation for `--modules N` modules (default 10) from a run's retrieved context, then scores:

`citation_presence`, `citation_validity`, `unsupported_citations`, `cited_symbol_coverage`.

Live calls, cost preflight, child run. Default model: `gpt-5.4-mini`.

### 8.11 `run`

```
deepwiki-bench run --list
deepwiki-bench run <recipe> [--set KEY=VALUE ...]
                            [--plan] [--dry-run] [--yes]
                            [--format FMT]
```

`--list` prints configured recipes. `--plan` prints stages, parameters, and estimated cost. `--set` overrides dotted config keys. Executes stages and chains child runs.

v1 recipes: `retrieval`, `retrieval-rerank`, `retrieval-purity`, `full`.

**Status:** registered. Recipes may use a legacy `command`/`base`/`stages` shape or an explicit `nodes`/`edges` graph. `--plan` never requires API keys and shows unpriced nodes as `n/a`; live runs enforce the unpriced and upper-bound cost gates before execution.

### 8.12 `runs`

```
deepwiki-bench runs list [--limit N] [--recipe TEXT] [--since ISO] [--format FMT]
deepwiki-bench runs show <run> [--format FMT]
deepwiki-bench runs delete <run> [--yes]
deepwiki-bench runs path <run>
```

`runs delete` removes the directory after confirmation; `--yes` skips. `runs show` lists artifact sizes.

`list`: run ID, recipe, created, repo, provider/model, headline metric, status. Default limit 20, newest first.

`show`: manifest, config snapshot, metrics, and artifact paths. `--json` returns the manifest envelope.

`delete`: confirms before removing the run directory; `--yes` skips. No cache exists to clear.

`path`: prints the absolute run directory.

### 8.13 `inspect`

```
deepwiki-bench inspect query <run> <query-id> [--top N] [--format FMT]
deepwiki-bench inspect chunk <run> <chunk-id> [--format FMT]
deepwiki-bench inspect source <path> [--start N] [--end N] [--format FMT]
```

`query`: query text, target span, and the top `--top` (default 10) hits with hit/miss badges and syntax-highlighted chunks.

`chunk`: chunk metadata, exact source span, and numbered source.

`source`: a source excerpt, optionally bounded by `--start`/`--end`.

No provider calls. Missing run/query/chunk exits 2.

### 8.14 `compare`

```
deepwiki-bench compare <run-a> <run-b>
    [--metric TEXT ...] [--fail-if-worse METRIC]
    [--report] [--out PATH] [--format FMT]
```

Side-by-side table: absolute values, deltas, CI overlap, and a plain-language verdict.

`--metric` limits the comparison (repeatable); default is every metric shared by both runs. `--fail-if-worse recall@5` exits 1 when run B is worse than run A on that metric. `--report` writes an HTML comparison to `--out` or `runs/<a>-vs-<b>.html`.

### 8.15 `report`

```
deepwiki-bench report <run> [--out PATH] [--open]
```

Writes a self-contained deterministic `report.html`: header, metric cards, CI bars, per-query failures, chunk viewer, manifest summary. `--out` defaults to `<run>/report.html`. `--open` launches the default browser. No provider calls, no `--format`.

### 8.16 `completion`

```
deepwiki-bench completion [bash|zsh|fish|powershell]
```

Prints the shell completion script. Defaults to `powershell` on Windows and `bash` elsewhere.

## 9. Run artifacts

```
runs/20261126T150412Z-retrieval-codex-rs/
  manifest.json
  config.toml          # resolved, secrets redacted
  chunks.jsonl
  queries.jsonl
  ranked.jsonl
  metrics.json
  metrics.csv
  per_query.csv
  report.html
  run.log
```

### 9.1 Run identity

Format: `<YYYYMMDDTHHMMSSZ>-<recipe>-<repo-slug>[-<name>]`.

Collisions append `-2`, `-3`. Runs are immutable. `rerank`, `purity`, and `generate` create child runs with `parent_run_id`. Retrieval writes a `status: running` manifest immediately after creating the directory, then finalizes it on success or failure; child runners write `running` before work where implemented and always write a failed manifest after a caught exception. `partial`, `cancelled`, and exit code 5 are specified but not emitted yet.

### 9.2 Manifest

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | int | Artifact schema version |
| `run_id` | string | Directory identity |
| `recipe` | string | `retrieval`, `rerank`, `purity`, `generate` |
| `created_at` | ISO 8601 UTC | Creation time |
| `status` | `running\|succeeded\|failed\|partial\|cancelled` | Final state |
| `parent_run_id` | string or null | Parent for child runs |
| `repo.path` | string | Absolute or config-relative repository path |
| `repo.revision` | string or null | Git HEAD if available |
| `repo.files` | int | Discovered file count |
| `queries.path` | string | Query file path |
| `queries.count` | int | Query count |
| `queries.digest` | string | SHA-256 of canonical queries |
| `chunking.strategy` | string | `cast` or `word` |
| `chunking.budget` | int | Budget value |
| `chunking.unit` | string | `chars` or `words` |
| `chunking.chunks` | int | Chunk count |
| `provider.name` | string | Provider |
| `provider.model` | string | Model |
| `provider.dimensions` | int or null | Vector dimensions |
| `config_digest` | string | SHA-256 of resolved config |
| `package_version` | string | `deepwiki-bench` version |
| `python_version` | string | Interpreter version |
| `usage.requests` | int | Provider requests |
| `usage.input_tokens` | int | Input tokens |
| `usage.output_tokens` | int | Output tokens |
| `usage.cost_usd` | float | Estimated cost |
| `metrics` | object | Metric name to float |
| `intervals` | object | Metric name to `[low, high]` |
| `artifacts` | array | `{name, path, sha256, bytes}` |
| `errors` | array | `{code, message, hint}` |

## 10. Interactive UX

### 10.1 Help

```
$ deepwiki-bench --help

  DeepWiki Bench
  measure what retrieval actually finds

  Start here
    init       create bench.toml
    doctor     check environment and credentials
    config     show the resolved configuration

  Prepare
    scan       discover corpus files
    chunks     build and inspect chunks
    questions  validate and audit query sets

  Evaluate
    retrieve   embed, retrieve, and score
    rerank     rerank a retrieval run
    purity     score chunk purity and coverage
    generate   evaluate generated documentation
    run        execute a named recipe

  Explore
    runs       list, show, delete runs
    inspect    inspect a query, chunk, or source span
    compare    compare two runs
    report     render an HTML report

  Utility
    completion print a shell completion script
```

Each command's `--help` shows usage, required options, defaults, a cost warning where applicable, examples, and exit codes.

### 10.2 Cost preflight

```
Live request · voyage-context-4
310 files · 3,235 chunks · 13 requests
~1.24M input tokens · est. $0.15 (upper $0.17)
Continue? [y/N]
```

- Panel on stderr; `[y/N]` via Click.
- `--yes` skips the prompt.
- `--no-input` without `--yes` exits 3 with `consent_required`.
- `--max-cost` is checked before the prompt and before any request.
- `--dry-run` prints the panel and exits 0.

### 10.3 Confirmation and interruption

- `runs delete` requires confirmation; `--yes` skips.
- Ctrl-C cancels cleanly, marks the run `cancelled` or `partial`, keeps written artifacts, prints the run path, and exits 130.
- No prompts when stdin is not a TTY.

## 11. Logging

- **loguru** is the only diagnostic logger.
- Default level: `WARNING`; `-v` → INFO; `-vv` → DEBUG; `-vvv` → TRACE; `-q` → ERROR.
- Sinks:
  - stderr console (Rich-aware for human mode, JSON with `--log-json`);
  - `runs/<run_id>/run.log` for run-creating commands;
  - optional `--log-file`.
- Bound fields on every run line: `run_id`, `command`; where applicable `parent_run_id`, `provider`, `model`.
- A single `InterceptHandler` routes stdlib logging from Click, providers, and SQLAlchemy into loguru.
- Redaction filter for API keys and connection strings.
- Logs never go to stdout.
- `--debug` prints tracebacks and forces DEBUG unless `-v`/`-vvv` is higher.

## 12. Error messages

Format:

```
✗ <what happened>
  <detail>
  Fix: <action>
  Try: <command>
```

No tracebacks unless `--debug`.

Examples:

```
✗ VOYAGE_API_KEY is not set.
  retrieve needs it for voyage-context-4.
  Fix: set VOYAGE_API_KEY in the environment.
  Try: deepwiki-bench doctor
```

```
✗ Upper-bound cost $0.42 exceeds --max-cost $0.25.
  No request was made.
  Fix: raise --max-cost or reduce the corpus/query count.
  Try: deepwiki-bench retrieve ... --max-cost 0.50
```

```
✗ questions.json is invalid: record 7 has start 14 after end 12.
  Fix: correct the span and re-run.
  Try: deepwiki-bench questions validate questions.json
```

## 13. First implementation slice

The CLI tree is fixed by this document. Commands are registered only when implemented; there are no stubs.

Slice 1 is implemented: the run spine, `retrieve`, `purity`, `compare`, `rerank`, `generate`, `inspect`, `runs`, `report`, `completion`, and the surrounding commands are registered. The original first-slice description below is retained as the historical scope; `rerank`, `generate`, and `inspect` were added in the same slice.

The first slice builds the run spine and `retrieve`:

- extend `models.py` with `RunSpec`, `RunManifest`, `RunResult`, `Usage`, `ArtifactRef`;
- production-compatible discovery and source loading in `source.py` / `corpus.py`;
- ported production cAST splitter and word-overlap chunker in `chunking.py`, with exact 1-based inclusive spans;
- live OpenAI, Voyage, and contextual Voyage transports behind injected protocols;
- `runners/retrieval.py` returning a typed result;
- deterministic JSON, JSONL, CSV, and HTML reporting;
- loguru setup and per-run log;
- Click root group, shared options, Rich rendering, and the `retrieve` command;
- `doctor`, `config show`, `runs list/show/path`, and `report` as the minimum surrounding UX.

Acceptance for the slice:

1. `deepwiki-bench doctor` reports no failures with keys present.
2. `deepwiki-bench retrieve ... --dry-run` prints the estimate and makes no request.
3. `deepwiki-bench retrieve ... --yes` performs a live run and writes the run directory.
4. `--json` returns the success envelope on stdout with no ANSI or log lines.
5. Missing key or cost ceiling exits 3 before any request.
6. `deepwiki-bench runs show <run>` and `deepwiki-bench report <run> --open` read only the run artifacts.
7. No cache is read or written.

## 14. Reserved for later

Not in v1, not registered in help:

- `questions generate`;
- `platform status|submit` and any Prefect, Postgres, Redis/Memurai, MLflow, SQL Server, gRPC, or FastMCP commands;
- multi-repository runs;
- negative, shuffled, graph-derived, and versioned-memory datasets;
- change-impact and cross-file evidence evaluators;
- `jsonl`/`csv` output;
- partial/cancelled run status and exit code 5;
- any cache command.

## 15. Metric definitions

| Metric | Definition |
|---|---|
| `recall@k` | Share of queries whose target span overlaps at least one top-k chunk (strict) |
| `first_line_recall@k` | Share of queries whose target start line is contained in a top-k chunk |
| `unit_recall@k` | Share of queries whose doc-start-to-function-end span overlaps a top-k chunk |
| `MRR` | Mean reciprocal rank of the first strict hit |
| `line_purity@k` | Share of top-k chunk lines that fall inside the target spans |
| `token_purity@k` | Token-weighted share of top-k chunk content inside target spans |
| `spill_rate@k` | Share of top-k chunks that extend beyond the target span |
| `coverage@k` | Share of target lines present anywhere in the top-k set |
| `hit_line_purity@k` | Line purity of the first hit chunk |
| `hit_token_purity@k` | Token purity of the first hit chunk |
| `hit_spill@k` | Whether the first hit chunk extends beyond the target |
| `citation_presence` | Citations found relative to expected |
| `citation_validity` | Citations that resolve to an expected span |
| `unsupported_citations` | Citations not present in cached context |
| `cited_symbol_coverage` | Expected symbols present in both context and prose |

Confidence intervals: 95% bootstrap, 2,000 resamples, fixed seed 0.

## 16. Provider defaults

| Provider | Model | Dimensions | Key |
|---|---|---|---|
| `openai` | `text-embedding-3-small` | 256 | `OPENAI_API_KEY` |
| `voyage` | `voyage-code-4` | 1024 | `VOYAGE_API_KEY` |
| `voyage-context` | `voyage-context-4` | 1024 | `VOYAGE_API_KEY` |
| `voyage` rerank | `rerank-3` | — | `VOYAGE_API_KEY` |
| `openai` generation | `gpt-5.4-mini` | — | `OPENAI_API_KEY` |

## 17. Implementation rules

- Click 8.5 and Rich 15. No Typer, no argparse.
- Click owns parsing, prompts, exit codes, and completion; Rich owns rendering.
- Core runners and evaluators import neither Click nor Rich.
- `--plain`, `--json`, `NO_COLOR`, and non-TTY operation are first-class, not afterthoughts.
- Every command is usable non-interactively with `--yes`/`--no-input` and a machine format.
- The CLI must never print a traceback by default.
- The document is the contract. Any interface change is recorded here first.
