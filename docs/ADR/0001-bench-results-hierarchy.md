# ADR 0001: Hierarchical bench-results records

- **Status:** Accepted
- **Date:** 2026-11-27
- **Decision owner:** deepwiki-open research bench
- **Supersedes:** none
- **Related:** `docs/AGENTS.md`, `docs/bench-results/`, ADR 0002 (documentation hygiene), `bench/deepwiki_bench/workflow.py`

## Problem

Bench runs are stored as flat directories containing canonical metadata, derived
metrics, and large raw artifacts. The live `codex-rs` evaluation produced ten
files per run, including a 6 MB `chunks.jsonl` and a 1.3 MB `ranked.jsonl`. At
100 evaluations this becomes:

- hundreds of sibling directories with no browsing structure;
- duplicated metadata spread across `manifest.json`, `metrics.csv`, and
  `report.html`;
- source-bearing artifacts in Git or in temporary directories that are
  eventually deleted;
- no stable, progressive entry point for an agent that needs one result without
  loading the whole catalog.

The repository already uses nested `AGENTS.md` files as a progressive router.
Bench results need the same shape, but the structured result data must not leak
into `AGENTS.md`.

## Background

`docs/AGENTS.md` reserves `docs/bench-results/` for bench-test results and
`docs/ADR/` for architectural decisions. The workflow kernel writes one workflow
manifest plus child run directories containing `manifest.json`, `metrics.csv`,
`metrics.json`, `per_query.csv`, `ranked.jsonl`, `chunks.jsonl`, and optional
`decisions.jsonl` / `report.html`.

The first real sample is a 310-file, 40-query `codex-rs` run:

- retrieval: `voyage-context-4`, 1,041,519 tokens, `$0.12498`;
- decider: `pplx-decider-v1.3`, packed size 5, `min_score=0.5`, 154,840
  tokens, `$0.00310`;
- purity: `$0`;
- total: `$0.12808`;
- retrieval first-line recall@1/@5/@10: `0.35 / 0.65 / 0.775`;
- decider first-line recall@1/@5/@10: `0.675 / 0.75 / 0.75`;
- decision quality against target overlap: AUC `0.978`, Brier `0.0415`,
  precision `0.667`, recall `0.909`.

That run is currently in `%TEMP%\bench-codex-rs` and is not durable.

Repository-wide documentation generation, `AGENTS.md` size caps, `llms.txt`,
and CI guards are deliberately out of scope here; they are ADR 0002.

## Goals

- Provide a deterministic, human- and agent-navigable hierarchy for 100+ runs.
- Keep the committed record small; keep raw source-bearing artifacts out of Git.
- Make one `run.json` the canonical record for a run.
- Generate all result indexes so links and counts cannot drift.
- Keep `AGENTS.md` a pure prose router: no tables, metrics, hashes, or artifact
  schema.
- Support multiple runs per configuration (replicates, seeds, reruns).
- Make publishing and indexing repeatable, testable CLI operations.

## Non-goals

- Building a database, web UI, or query engine for results.
- Committing embeddings, chunks, ranked lists, or HTML reports.
- Replacing MLflow, SQL Server, or an external artifact store.
- Automatically planning experiments or claiming statistical significance.
- Changing the workflow kernel or its graph model.
- Defining repository-wide docs hygiene; that is ADR 0002.

## Decision

Adopt a five-part storage hierarchy:

```
repo / campaign / experiment / variant / runs / <run_id>
```

The first four levels are semantic. `runs/<run_id>/` is the mechanical storage
level that lets a variant have multiple runs.

At every semantic level and every run:

- **`AGENTS.md`** is a generated prose router. No schema, no tables, no metrics,
  no artifact hashes, no volatile counts. It answers “what is this level and
  which child should I read next?”
- **`INDEX.md`** is the generated structured catalog. It owns the tables,
  counts, latest run, headline metrics, costs, and artifact links.
- **`meta.json`** is the hand-authored prose source for `AGENTS.md` (repo
  notes, campaign question, experiment hypothesis, variant notes).
- **`run.json`** is canonical for a run.
- **`index.json`** at the bench-results root is the machine catalog.

`AGENTS.md` is generated from `meta.json` plus child directory names. It is
stable across runs and safe to load into system context. Scientific and
artifact data lives in `INDEX.md` / `run.json` and is therefore loaded only
when an agent asks for it.

## Proposed solution

### 1. Taxonomy

- **repo** — the target codebase, e.g. `codex-rs`.
- **campaign** — the research question, e.g. `decider-quality`,
  `zoekt-vs-dense`, `chunking-strategy`.
- **experiment** — the controlled comparison within a campaign, e.g.
  `packed-vs-pointwise`, `threshold-sweep`, `310-vs-620-files`.
- **variant** — one arm/configuration, e.g.
  `voyage-context-4__pplx-packed5-min0.5`.
- **run** — one execution of a variant, identified by a timestamp and optional
  replicate suffix.

Dataset size, commits, model versions, `top_k`, `min_score`, and cost belong in
`run.json`, not in directory names.

### 2. On-disk layout

```
docs/bench-results/
├── AGENTS.md                         # generated prose: policy + repo links
├── INDEX.md                         # generated: repo table
├── index.json                       # generated machine catalog
├── meta.json                        # root policy prose
├── .artifacts/                      # ignored raw store
│   └── <repo>/<campaign>/<experiment>/<variant>/<run_id>/
└── codex-rs/
    ├── AGENTS.md                    # generated prose: repo notes + campaign links
    ├── INDEX.md                     # generated: campaign table
    ├── meta.json                    # repo notes
    └── decider-quality/
        ├── AGENTS.md
        ├── INDEX.md
        ├── meta.json                # campaign question
        └── packed-vs-pointwise/
            ├── AGENTS.md
            ├── INDEX.md
            ├── meta.json            # experiment hypothesis
            └── voyage-context-4__pplx-packed5-min0.5/
                ├── AGENTS.md
                ├── INDEX.md
                ├── meta.json        # variant notes
                └── runs/
                    └── 2026-11-27T1121Z/
                        ├── AGENTS.md      # run notes + links
                        ├── INDEX.md       # generated run record
                        ├── run.json       # canonical
                        ├── questions.json
                        ├── metrics/
                        │   ├── ret.csv
                        │   ├── dec.csv
                        │   └── pur.csv
                        └── decisions.jsonl
```

`runs/<timestamp>/` exists even for the first run, so adding a replicate never
changes the shape.

### 3. `AGENTS.md` contract

`AGENTS.md` is generated prose, not a data file. It may contain:

- a title and one or two sentences of context from `meta.json`;
- links to child `AGENTS.md` files;
- a link to `INDEX.md`;
- at run level, `run.json.notes` and links to `INDEX.md` / `run.json`.

It must not contain:

- markdown tables;
- run counts, latest-run IDs, or timestamps;
- metrics, costs, scores, or thresholds;
- artifact paths, hashes, or inline decisions;
- campaign/experiment data that belongs in `meta.json` or `INDEX.md`.

This keeps the file stable across runs and short enough to load in the
root-to-run `AGENTS.md` chain. The caps and CI guard are defined by ADR 0002.

Example repo `AGENTS.md`:

```markdown
# codex-rs

Target codebase for the decider experiments. Rust workspace; sample file caps
live in each run's `run.json`.

Campaigns:
- [decider-quality](decider-quality/AGENTS.md)

Current table: [INDEX.md](INDEX.md).
```

Example variant `AGENTS.md`:

```markdown
# voyage-context-4__pplx-packed5-min0.5

Voyage contextual retrieval; Perplexity packed decider; pack_size=5,
min_score=0.5.

Runs:
- [2026-11-27T1121Z](runs/2026-11-27T1121Z/AGENTS.md)

Current table: [INDEX.md](INDEX.md).
```

### 4. `INDEX.md` contract

`INDEX.md` is fully generated by `results index`; it is never hand-edited.
It is the schema-bearing sister file.

- root: `repo | campaigns | runs | latest`
- repo: `campaign | question | experiments | runs | latest`
- campaign: `experiment | variants | runs | best headline | updated`
- experiment: `variant | config | runs | headline | cost`
- variant: `run | date | headline | cost | status`
- run: `node | kind | headline | cost` plus provenance and artifact links

The tables are deterministic and sorted: lexical for names, newest-first for
runs. `INDEX.md` may change on every run; `AGENTS.md` should not.

### 5. `meta.json`

`meta.json` is the hand-authored prose source for one level:

```json
{
  "kind": "campaign",
  "title": "Decider quality",
  "question": "Does the decider improve top-k ranking over dense retrieval?",
  "success": "Compare first-line recall and decision calibration.",
  "notes": "Do not compare across campaigns without matching the target revision."
}
```

Kinds: `root`, `repo`, `campaign`, `experiment`, `variant`.
`publish` creates a minimal `meta.json` when a level is first created; the
researcher edits it. `index` tolerates a missing file but uses a deterministic
default (`kind`, slug-derived title, empty prose).

Run notes live in `run.json.notes`, not in a separate `meta.json`.

### 6. `run.json`

One canonical record per run. Proposed fields:

```json
{
  "schema_version": 1,
  "run_id": "2026-11-27T1121Z",
  "created_at": "2026-11-27T11:21:33Z",
  "repo": {
    "name": "codex-rs",
    "relative_path": "codex-rs",
    "revision": "f67868d05034d989bcda1503795039cd7ac8e6a3",
    "dirty": false,
    "tree_digest": "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
  },
  "campaign": "decider-quality",
  "experiment": "packed-vs-pointwise",
  "variant": "voyage-context-4__pplx-packed5-min0.5",
  "recipe": {"workflow": "codex_rs_310", "graph_digest": "...", "nodes": []},
  "input": {
    "files": 310,
    "bytes": 5141805,
    "queries": 40,
    "questions_digest": "..."
  },
  "code": {
    "bench_revision": "e55b2c1",
    "bench_dirty": false,
    "code_digest": "...",
    "package_version": "0.1.0",
    "python_version": "3.14.9"
  },
  "nodes": [
    {
      "node_id": "ret",
      "kind": "retrieve",
      "metrics": {"first_line_recall@1": 0.35},
      "usage": {"requests": 29, "input_tokens": 1041519, "cost_usd": 0.12498}
    }
  ],
  "headline": {"metric": "dec.first_line_recall@1", "value": 0.675},
  "usage": {
    "requests": 109,
    "input_tokens": 1196359,
    "output_tokens": 0,
    "cost_usd": 0.12808
  },
  "artifacts": {
    "retention_mode": "local_gitignored",
    "artifact_uri": "file://docs/bench-results/.artifacts/codex-rs/decider-quality/packed-vs-pointwise/voyage-context-4__pplx-packed5-min0.5/2026-11-27T1121Z",
    "workflow_manifest_sha256": "...",
    "questions_sha256": "...",
    "decisions_sha256": "...",
    "chunks_sha256": "...",
    "ranked_sha256": "...",
    "inline_decisions": true
  },
  "notes": "Single live sample; not a statistical benchmark."
}
```

Rules:

- `run_id` equals the directory name and matches
  `^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{4}Z(?:-r[0-9]+)?$`.
- `repo`, `campaign`, `experiment`, and `variant` match their directory names.
- Metrics are copied from child `metrics.csv`; none are invented.
- `headline` defaults to the decider node’s `first_line_recall@1`, falling back
  to retrieval; the selector is recorded.
- All stored filesystem references are repository-relative POSIX paths or uniform
  URIs (`file://...`, `s3://...`). Host-local absolute paths are never committed.
- Unknown fields are rejected during write (`extra="forbid"`), but readers ignore
  newer non-breaking fields for forward-compatibility.
- `usage` reflects provider-billed token totals.

### 7. Artifact policy

Committed to Git per run:

- `run.json`
- `questions.json` when the source query file is available
- `metrics/*.csv`
- `decisions.jsonl` when `<= 1 MiB`
- `AGENTS.md`, `INDEX.md`

Never committed to Git:

- `chunks.jsonl` (source text)
- `ranked.jsonl` (source text, regenerable)
- `queries.jsonl` (query text; `questions.json` is the dataset record)
- `report.html`
- embeddings and raw provider payloads

Durable raw retention:

By default, raw artifacts are archived into the repository-local gitignored store:
```
docs/bench-results/.artifacts/<repo>/<campaign>/<experiment>/<variant>/<run_id>/
```
`.artifacts/` is ignored by Git and verified by blob-size guards.
Optionally, an external blob store URI may be provided via `--artifact-root` (e.g.
`s3://my-bucket/...` or `gs://...`). If archival is skipped, `retention_mode` is
`metadata_only`, `artifact_uri` is `null`, and hashes are still recorded.

### 8. Generated indexes

`docs/bench-results/index.json`:

```json
{
  "schema_version": 1,
  "runs": [
    {
      "run_id": "2026-11-27T1121Z",
      "repo": "codex-rs",
      "campaign": "decider-quality",
      "experiment": "packed-vs-pointwise",
      "variant": "voyage-context-4__pplx-packed5-min0.5",
      "created_at": "2026-11-27T11:21:33Z",
      "headline": {"metric": "dec.first_line_recall@1", "value": 0.675},
      "usage": {"cost_usd": 0.12808},
      "path": "codex-rs/decider-quality/packed-vs-pointwise/voyage-context-4__pplx-packed5-min0.5/runs/2026-11-27T1121Z"
    }
  ]
}
```

`index.json` is generated from `run.json`; it is never hand-edited. Volatile
non-deterministic timestamps (`generated_at`) are omitted so byte-for-byte
`--check` remains reproducible. Per-level `index.json` files are omitted;
`INDEX.md` is the browsing surface.

## Code outline

### Module: `bench/deepwiki_bench/results.py`

This module owns models, publishing, rendering, and indexing. It does not import
the CLI or workflow runtime types beyond the manifest JSON shape.

```python
class ResultsError(ValueError):
    """Invalid slug, record, duplicate id, or inconsistent path."""

class RepoRef(BenchModel):
    name: str
    path: str
    revision: str | None = None
    dirty: bool | None = None
    worktree_digest: str | None = None

class InputStats(BenchModel):
    files: int
    bytes: int
    queries: int
    questions_digest: str | None = None

class CodeRef(BenchModel):
    bench_revision: str | None
    bench_dirty: bool | None
    code_digest: str
    package_version: str
    python_version: str

class NodeRecord(BenchModel):
    node_id: str
    kind: str
    metrics: dict[str, float] = Field(default_factory=dict)
    usage: Usage = Field(default_factory=Usage)

class Headline(BenchModel):
    metric: str
    value: float

class ArtifactRecord(BenchModel):
    source_run_dir: str
    artifact_root: str | None = None
    workflow_manifest_sha256: str
    questions_sha256: str | None = None
    decisions_sha256: str | None = None
    inline_decisions: bool = False

class RunRecord(BenchModel):
    schema_version: int = 1
    run_id: str
    created_at: datetime
    repo: RepoRef
    campaign: str
    experiment: str
    variant: str
    recipe: dict[str, Any]
    input: InputStats
    code: CodeRef
    nodes: tuple[NodeRecord, ...]
    headline: Headline
    usage: Usage
    artifacts: ArtifactRecord
    notes: str | None = None

class LevelMeta(BenchModel):
    kind: Literal["root", "repo", "campaign", "experiment", "variant"]
    title: str
    description: str = ""
    question: str | None = None
    success: str | None = None
    hypothesis: str | None = None
    notes: str | None = None
    policy: tuple[str, ...] = ()
```

Functions:

```python
def validate_slug(value: str, *, field: str) -> str:
    """Lowercase path segment; reject '', '.', '..', '/', '\\', and absolute paths."""

def discover_runs(root: Path) -> tuple[RunRecord, ...]:
    """The single enumeration of the hierarchy. Walk ``root/**/run.json``,
    validate each record, reject duplicates and path/metadata mismatches, and
    sort by (repo, campaign, experiment, variant, created_at)."""

def publish_run(
    workflow_run_dir: Path,
    *,
    root: Path,
    repo: str,
    campaign: str,
    experiment: str,
    variant: str,
    run_id: str | None = None,
    notes: str | None = None,
    questions: Path | None = None,
    artifact_root: Path | None = None,
    archive_artifacts: bool = False,
    force: bool = False,
) -> Path:
    """Create one run record, copy small artifacts, ensure level metadata,
    optionally archive raw child runs, and refresh the hierarchy."""

def index_results(
    root: Path,
    *,
    check: bool = False,
) -> tuple[Path, ...]:
    """Regenerate every AGENTS.md and INDEX.md plus index.json. Return changed
    paths. In check mode, return stale paths and do not write."""

def render_agents(
    *,
    level: str,
    meta: LevelMeta,
    children: Sequence[str],
    run: RunRecord | None = None,
) -> str:
    """Generated prose router. No tables, metrics, hashes, or artifact paths."""

def render_index(
    *,
    level: str,
    meta: LevelMeta,
    runs: Sequence[RunRecord],
) -> str:
    """Generated structured catalog for one level."""

def load_meta(path: Path, *, kind: str, fallback_title: str) -> LevelMeta:
    """Read meta.json; use a deterministic default when absent."""

def ensure_meta(path: Path, *, kind: str, title: str) -> LevelMeta:
    """Create a minimal meta.json if missing; never overwrite an existing one."""

def write_if_changed(path: Path, content: str, *, check: bool) -> bool:
    """Write atomically or compare; return True when content differs."""
```

`publish_run` algorithm:

1. Validate `repo`, `campaign`, `experiment`, `variant`, and `run_id` slugs.
2. Load `<workflow_run_dir>/manifest.json`; require `status == "succeeded"`.
3. Derive `run_id = created_at.strftime("%Y-%m-%dT%H%MZ")`; append `-r2` if the
   target exists and `force` is false.
4. Build `RunRecord` from the workflow manifest:
   - repo/code/input from provenance;
   - nodes from `node_runs`;
   - headline from decider `first_line_recall@1`, falling back to retrieval;
   - usage from `total_usage`.
5. Create `root/repo/campaign/experiment/variant/runs/<run_id>/`.
6. Copy `questions.json` from `--questions` or the first retrieval node’s
   `manifest.json.queries.path`.
7. Copy each node’s `metrics.csv` to `metrics/<node_id>.csv`.
8. Copy `decisions.jsonl` from a decider node when `<= 1 MiB`; hash it and set
   `inline_decisions=true`.
9. If `archive_artifacts`, copy each node’s child run to
   `artifact_root/<node_id>/`; default root
   `docs/bench-results/.artifacts/<repo>/<campaign>/<experiment>/<variant>/<run_id>`.
10. Ensure `meta.json` exists at the repo, campaign, experiment, and variant
    levels; never overwrite existing prose.
11. Write `run.json` with `runio.write_json`.
12. Call `index_results(root)`.
13. Return the run directory.

`index_results` algorithm:

1. `discover_runs(root)` is the only enumeration. No hand-maintained list.
2. Group records by repo, campaign, experiment, variant.
3. For each level, load `meta.json`, render `AGENTS.md`, render `INDEX.md`, and
   `write_if_changed`.
4. Write `index.json` from the same records.
5. In `check` mode, compare every generated file and return stale paths without
   writing.
6. Validate every child link emitted by `AGENTS.md` and `INDEX.md` resolves to a
   directory or file that exists.

`AGENTS.md` caps, `llms.txt`, and the CI/precommit guard are defined by ADR
0002. This generator participates in that repository-wide check; it does not
define a second cap or docs-generation policy.

### CLI outline

Add a `results` group to `bench/deepwiki_bench/cli.py`:

```text
deepwiki-bench results publish <workflow-run-dir>
    --repo TEXT --campaign TEXT --experiment TEXT --variant TEXT
    [--run-id TEXT] [--notes TEXT] [--questions PATH]
    [--artifact-root PATH] [--archive-artifacts] [--force]

deepwiki-bench results index [--root PATH] [--check]
```

- `publish` calls `publish_run` and prints the run directory.
- `index` defaults to `docs/bench-results`.
- `--check` exits 1 and lists stale generated files; the separate ADR 0002
  guard reports `AGENTS.md` cap violations.
- Validation errors exit 2; I/O errors exit 4; stale failures exit 1.

### Tests

Add `bench/tests/test_results.py`:

1. `test_publish_writes_run_json_metrics_and_small_decisions`
2. `test_publish_does_not_copy_chunks_or_ranked_lists`
3. `test_publish_copies_questions_from_retrieval_manifest`
4. `test_publish_rejects_mismatched_metadata_paths`
5. `test_publish_rejects_duplicate_run_id_without_force`
6. `test_index_is_idempotent`
7. `test_index_check_detects_stale_tables`
8. `test_every_run_appears_in_index`
9. `test_every_index_link_resolves`
10. `test_agents_router_contains_no_tables_metrics_or_hashes`
11. `test_multiple_runs_under_one_variant_render_newest_first`
12. `test_slug_rejects_traversal_and_separators`

Fixtures: a minimal workflow manifest, three child run directories with
`metrics.csv`, one `decisions.jsonl`, and a temporary hierarchy root. No live
provider is required.

### Migration of the existing codex-rs run

Target:

```
docs/bench-results/codex-rs/decider-quality/packed-vs-pointwise/
  voyage-context-4__pplx-packed5-min0.5/runs/2026-11-27T1121Z/
```

Steps:

1. `publish` from
   `%TEMP%\bench-codex-rs\runs\20261127T112133Z-codex_rs_310-codex-rs-codex-rs-310`.
2. Copy `questions.json` and the decider `decisions.jsonl` (154 KB).
3. Copy the three `metrics.csv` files and per-query CSVs.
4. Leave `chunks.jsonl` and `ranked.jsonl` in the artifact store.
5. Add `docs/bench-results/AGENTS.md` (generated) and
   `docs/bench-results/.artifacts/` (ignored).
6. Run `deepwiki-bench results index --check`.
7. Link the hierarchy from `docs/AGENTS.md`.

The run is a single sample, not a benchmark. Its `notes` field must say so.

## Alternatives considered

### Flat `docs/bench-results/<run-id>/`

Rejected. It recreates the current clutter at 100 runs and provides no
campaign/experiment grouping.

### `repo / date / run`

Rejected. Chronology is easy, but comparing variants across dates and
experiments means jumping across date directories. Campaigns are the unit of
research questions, not dates.

### `experiment / variant / run` without repo

Rejected. Cross-repo campaigns are rare; repo-first keeps the top level small
and matches how target-specific results are discussed.

### Put result tables in `AGENTS.md`

Rejected. `AGENTS.md` is loaded into system context; metrics, artifact hashes,
and run tables would churn the context and turn a router into a schema. Tables
belong in `INDEX.md`; canonical data belongs in `run.json`.

### Commit all artifacts

Rejected. Chunks contain source text, ranked lists are regenerable, and 100 runs
would add hundreds of megabytes.

## Consequences

Positive:

- progressive disclosure for agents and humans;
- one canonical `run.json` per run;
- generated indexes cannot drift;
- `AGENTS.md` remains small and stable;
- multiple runs per variant are supported without renaming variants;
- raw artifacts are explicitly external.

Negative:

- publishing is a separate step; unpublished runs are invisible;
- `meta.json` is another file to maintain;
- the generator and path validation must be tested;
- `.artifacts/` needs a retention/cleanup policy.

Mitigations:

- `results index --check` in CI;
- `publish` is the only writer of `run.json`;
- `meta.json` is only created when missing, never overwritten;
- tests cover idempotence, stale detection, traversal, duplicates, and orphan
  links.

## Rollout

1. Add `results.py`, the `results` CLI group, and tests.
2. Add the shared documentation-hygiene guard from ADR 0002.
3. Create the root `docs/bench-results/AGENTS.md`, `INDEX.md`, `index.json`, and
   `meta.json`.
4. Publish the codex-rs run and verify the six-level path.
5. Update `docs/AGENTS.md` links and `.gitignore`.
6. Run `deepwiki-bench results index --check` and the full bench suite.
7. Commit as `docs(bench): add hierarchical results records`.

## Acceptance criteria

- `results publish` creates the exact hierarchy above.
- `run.json` validates and path fields match directories.
- `AGENTS.md` files contain no tables, metrics, costs, hashes, or artifact
  paths.
- `INDEX.md` and `index.json` regenerate idempotently.
- Every run appears exactly once in the root index; every generated link
  resolves.
- `results index --check` returns nonzero for stale files.
- No `chunks.jsonl` or `ranked.jsonl` is committed.
- The codex-rs run is discoverable from `docs/AGENTS.md` in at most six links.
- `pytest bench\tests tests\bench` remains green.

## Open questions

None blocking. Defaults to revisit:

1. `decisions.jsonl` inline at `<= 1 MiB`, or always external.
2. Archive raw child runs by default, or require `--archive-artifacts`.
