---
title: "Bench output contract implementation plan"
description: "Task-by-task plan for ADR-0005: optional MyST reports, per-stage summaries, and removal of the results hierarchy."
date: 2026-12-08
keywords:
  - benchmark
  - implementation-plan
  - adr-0005
  - myst
status: "Implemented"
---

# Bench Output Contract Implementation Plan

> **For agentic workers:** Hybrid execution: implement Tasks 1–13 natively, with phase-gated reviews after Tasks 5, 8, and 11 and a final whole-branch review. Steps use checkbox (`- [ ]`) syntax for tracking.

```{note} Status
Implemented. ADR 0005 is accepted; the task history is in the branch commits and
the SDD ledger. The final whole-branch review remains.
```

**Goal:** Implement ADR-0005: a benchmark run writes at most one optional MyST report at a caller-supplied path, prints one summary line per stage by default, and keeps no results hierarchy or tracker.

**Architecture:** Add a pure report model/renderer and a linear pipeline that runs the existing retrieval, rerank, purity, and generate runners inside a temporary workspace. The CLI owns the only durable write. After the new `run` command satisfies the output contract, delete the results hierarchy, the old postprocess commands, the observability exporter, and the workflow graph.

**Tech Stack:** Python 3.13+, Click, Pydantic, pytest, MyST Markdown. Static analysis with `ruff`, `ty`, `basedpyright`, `mypy`, and `ast-grep` (`sg`).

**Spec:** `docs/ADR/0005-benchmark-output-contract.myst.md` and `docs/plans/2026-12-08-bench-interface-design.myst.md`

## Global Constraints

- A run writes at most one durable file: the `--output` MyST report. Default runs write no files.
- Default stdout is one summary line per stage. No headers, tables, panels, artifact lists, or per-query rows.
- `--quiet` suppresses stdout. `--json` encodes the same summary. `--output -` writes the full report to stdout and suppresses the summary.
- `--quiet` with `--output -`, and `--json` with `--output -`, are usage errors (exit 2).
- No results hierarchy, `run.json`, generated catalogs, or required tracker.
- Preserve benchmark metrics, controls, and comparability. Do not change metric definitions.
- Keep the temporary workspace internal; it must be removed after the run and must not appear in the report.
- Use `uv run --project bench --locked --extra test ...` for bench tests.
- All repository text files use LF. Commit with conventional subjects (`feat(bench): ...`, `refactor(bench): ...`, `docs(bench): ...`).
- Do not modify `api/` behavior.

## Review Focus

- A default run leaves no files behind, including temp directories.
- `--output PATH` writes exactly one file at that path, not a run directory or catalog.
- `--output -` prints the report and nothing else; it never mixes with the summary.
- A failed run does not write a partial report.
- Retrieval metrics from the new pipeline equal the existing `RetrievalRunner` metrics on the same fixture.
- No stale imports or help entries remain after the old modules are removed.
- The report carries provenance and limitations; it is not a metrics-only dump.

---

### Task 1: Report model and MyST renderer

**Files:**
- Create: `bench/deepwiki_bench/report.py`
- Test: `bench/tests/test_report.py`

**Interfaces:**
- Produces:
  - `StageReport(name: str, metrics: Mapping[str, float], intervals: Mapping[str, tuple[float, float]] = {}, per_query: Mapping[str, Mapping[str, float]] = {}, usage: Mapping[str, float] = {}, duration_ms: float = 0.0, details: Mapping[str, Any] = {})`
  - `ReportProvenance(repo_path: str, repo_revision: str | None, repo_dirty: bool | None, questions_digest: str | None, bench_version: str, python_version: str, generated_at: str)`
  - `BenchmarkReport(title: str, run_id: str, provenance: ReportProvenance, config: Mapping[str, Any], stages: Sequence[StageReport], limitations: Sequence[str], schema_version: int = 1)`
  - `render_myst(report: BenchmarkReport) -> str`
  - `write_report(path: Path, text: str) -> None`

- [ ] **Step 1: Write the failing tests**

Create `bench/tests/test_report.py` with:

```python
import json
from pathlib import Path

from deepwiki_bench.report import (
    BenchmarkReport,
    ReportProvenance,
    StageReport,
    render_myst,
    write_report,
)


def _report() -> BenchmarkReport:
    return BenchmarkReport(
        title="Benchmark report: codex-rs / retrieve,rerank",
        run_id="20261208T2210Z",
        provenance=ReportProvenance(
            repo_path="C:/repo/codex-rs",
            repo_revision="0000000",
            repo_dirty=False,
            questions_digest="abc123",
            bench_version="0.1.0",
            python_version="3.14.9",
            generated_at="2026-12-08T22:10:00Z",
        ),
        config={"chunker": "cast", "budget": 1400, "provider": "openai"},
        stages=(
            StageReport(
                name="retrieve",
                metrics={"recall@5": 0.94, "mrr": 0.882},
                intervals={"recall@5": (0.904, 0.968), "mrr": (0.84, 0.92)},
                per_query={"q1": {"recall@5": 1.0, "mrr": 1.0}},
                usage={"cost_usd": 0.195, "input_tokens": 120000},
                duration_ms=12400,
            ),
            StageReport(
                name="rerank",
                metrics={"recall@5": 0.96, "mrr": 0.898},
                intervals={"recall@5": (0.93, 0.98)},
                per_query={"q1": {"recall@5": 1.0}},
                usage={"cost_usd": 0.02},
                duration_ms=3100,
            ),
        ),
        limitations=("n=100 synthetic queries", "95% bootstrap intervals"),
    )


def test_render_myst_includes_identity_and_stage_metrics() -> None:
    text = render_myst(_report())

    assert text.startswith("---\n")
    assert 'run_id: "20261208T2210Z"' in text
    assert "## Summary" in text
    assert "## Configuration" in text
    assert "## Provenance" in text
    assert "## Stage results" in text
    assert "## Per-query appendix" in text
    assert "## Limitations" in text
    assert "recall@5" in text
    assert "0.940" in text
    assert "n=100 synthetic queries" in text


def test_machine_readable_block_is_valid_json() -> None:
    text = render_myst(_report())
    marker = "`" * 3 + "{code-block} json\n"
    payload = json.loads(text.split(marker, 1)[1].split("\n" + "`" * 3, 1)[0])

    assert payload["schema_version"] == 1
    assert payload["run_id"] == "20261208T2210Z"
    assert payload["stages"][0]["name"] == "retrieve"
    assert payload["stages"][0]["metrics"]["recall@5"] == 0.94
    assert "per_query" not in payload["stages"][0]


def test_write_report_creates_one_file(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "report.myst.md"
    write_report(target, "# Report\n")

    assert target.read_text(encoding="utf-8") == "# Report\n"
    assert sorted(p.name for p in target.parent.iterdir()) == ["report.myst.md"]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_report.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'deepwiki_bench.report'`.

- [ ] **Step 3: Implement `bench/deepwiki_bench/report.py`**

Use stdlib only. `render_myst` must be pure: no file I/O. `write_report` writes atomically (temporary sibling then `replace`), creates parent directories, and uses `encoding="utf-8", newline="\n"`.

The rendered document must contain:

- YAML front matter with `title`, `description`, `date`, `run_id`, `repo`, `revision`, `dirty`, `stages`, `schema_version`.
- `## Summary`: one row per stage metric with value and interval.
- `## Configuration`: a key/value table from `report.config`.
- `## Provenance`: repo path, revision, dirty state, questions digest, bench version, Python version, generated timestamp.
- `## Stage results`: one `### <stage>` subsection per stage with a metric table, usage, and duration.
- `## Per-query appendix`: one table per stage with query rows and metric columns.
- `## Limitations`: bullet list.
- `## Machine-readable summary`: a `{code-block} json` fenced block with `schema_version`, `run_id`, and aggregate stage data (no per-query, no source text, no credentials).

Escape `|` in table cells as `\|`. Format metric values with three decimals and intervals as `[low, high]`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_report.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add bench/deepwiki_bench/report.py bench/tests/test_report.py
git commit -m "feat(bench): add MyST report model"
```

---

### Task 2: Per-stage summary formatter

**Files:**
- Create: `bench/deepwiki_bench_cli/summary.py`
- Test: `bench/tests/test_cli_summary.py`

**Interfaces:**
- Consumes: `StageReport` from Task 1.
- Produces:
  - `format_stage_summary(stage: StageReport) -> str`
  - `format_summary(stages: Sequence[StageReport]) -> str`
  - `summary_payload(stages: Sequence[StageReport]) -> list[dict[str, Any]]`

- [ ] **Step 1: Write the failing tests**

Create `bench/tests/test_cli_summary.py` with:

```python
from deepwiki_bench.report import StageReport
from deepwiki_bench_cli.summary import format_summary, summary_payload


def _stages() -> tuple[StageReport, ...]:
    return (
        StageReport(
            name="retrieve",
            metrics={"recall@5": 0.94, "mrr": 0.882},
            intervals={"recall@5": (0.904, 0.968)},
            per_query={"q1": {"recall@5": 1.0}},
            usage={"cost_usd": 0.195},
            duration_ms=12400,
        ),
        StageReport(
            name="rerank",
            metrics={"recall@5": 0.96, "mrr": 0.898},
            intervals={"recall@5": (0.93, 0.98)},
            per_query={"q1": {"recall@5": 1.0}},
            usage={"cost_usd": 0.02},
            duration_ms=3100,
            details={"baseline": {"recall@5": 0.94}},
        ),
    )


def test_summary_is_one_line_per_stage() -> None:
    lines = format_summary(_stages()).splitlines()

    assert len(lines) == 2
    assert lines[0].startswith("retrieve |")
    assert lines[1].startswith("rerank")


def test_summary_uses_headline_metrics_and_no_per_query() -> None:
    text = format_summary(_stages())

    assert "recall@5" in text
    assert "mrr" in text
    assert "0.195" in text
    assert "q1" not in text
    assert "per_query" not in text


def test_rerank_summary_reports_delta() -> None:
    text = format_summary(_stages())

    assert "+0.020 recall@5" in text


def test_summary_payload_is_compact() -> None:
    payload = summary_payload(_stages())

    assert [item["stage"] for item in payload] == ["retrieve", "rerank"]
    assert set(payload[0]) == {"stage", "metrics", "intervals", "usage", "duration_ms"}
    assert "per_query" not in payload[0]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_cli_summary.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'deepwiki_bench_cli.summary'`.

- [ ] **Step 3: Implement `bench/deepwiki_bench_cli/summary.py`**

Headline metrics by stage:

```python
_HEADLINE = {
    "retrieve": ("recall@5", "mrr"),
    "rerank": ("recall@5", "mrr"),
    "purity": ("hit_line_purity@5", "coverage@5"),
    "generate": ("citation_validity", "citation_presence"),
    "decider": ("recall@5", "mrr"),
}
```

`format_stage_summary` returns a single line: stage name, headline metrics with intervals, cost from `usage["cost_usd"]`, and duration in seconds. If the stage is `rerank` and `details["baseline"]` contains a headline metric, append `+/-delta metric`; skip the delta when the baseline value is `None`. `format_summary` joins lines with `\n`. `summary_payload` returns one dict per stage with only `stage`, `metrics`, `intervals`, `usage`, and `duration_ms`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_cli_summary.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add bench/deepwiki_bench_cli/summary.py bench/tests/test_cli_summary.py
git commit -m "feat(bench): add per-stage summary formatter"
```

---

### Task 3: Run configuration and linear pipeline

**Files:**
- Create: `bench/deepwiki_bench/run_config.py`
- Create: `bench/deepwiki_bench/pipeline.py`
- Test: `bench/tests/test_pipeline.py`

**Interfaces:**
- Consumes: `StageReport`, `BenchmarkReport`, `ReportProvenance` from Task 1; `RunSpec`, `RetrievalRunner`.
- Produces:
  - `RunConfig` frozen dataclass with the fields listed below and `to_spec(out_dir: Path) -> RunSpec`.
  - `PipelineResult(report: BenchmarkReport, stages: tuple[StageReport, ...])`
  - `run_pipeline(config: RunConfig, *, workspace: Path, provider: Any, reranker: Any = None, generator: Any = None) -> PipelineResult`

`RunConfig` fields:

```python
repository: Path
questions: Path | None = None
stages: tuple[str, ...] = ("retrieve",)
provider: str = "openai"
model: str = "text-embedding-3-small"
dimensions: int | None = None
chunker: str = "cast"
budget: int = 1400
word_budget: int = 350
word_overlap: int = 100
top_k: int = 10
k_values: tuple[int, ...] = (1, 5, 10)
stride: int = 1
max_files: int | None = None
extensions: tuple[str, ...] = (".rs",)
exclude: tuple[str, ...] = ()
max_cost: float = 5.0
rerank_model: str = "rerank-3"
rerank_top_n: int = 20
generate_model: str = "gpt-5.4-mini"
generate_modules: int = 10
```

- [ ] **Step 1: Write the failing tests**

Create `bench/tests/test_pipeline.py` with:

```python
import json
from pathlib import Path

from deepwiki_bench.pipeline import run_pipeline
from deepwiki_bench.run_config import RunConfig
from deepwiki_bench.runners.retrieval import RetrievalRunner


class FakeProvider:
    requests = 1
    input_tokens = 42

    def embed_documents(self, texts):
        return [[float(len(text) % 17 + 1), 1.0, 0.5] for text in texts]

    def embed_queries(self, texts):
        return [[float(len(text) % 17 + 1), 0.5, 1.0] for text in texts]


def _fixture(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.rs").write_text("/// Alpha.\nfn alpha() {}\n", encoding="utf-8")
    questions = tmp_path / "questions.json"
    questions.write_text(
        json.dumps(
            [
                {
                    "query": "where is alpha",
                    "file": "lib.rs",
                    "doc_start": 1,
                    "start": 2,
                    "end": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    return repo, questions


def test_run_config_rejects_unknown_stage(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    try:
        RunConfig(repository=repo, questions=questions, stages=("retrieve", "bogus"))
    except ValueError as exc:
        assert "bogus" in str(exc)
    else:
        raise AssertionError("unknown stage must be rejected")


def test_pipeline_retrieval_builds_report(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(repository=repo, questions=questions)

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
    )

    assert result.report.stages[0].name == "retrieve"
    assert result.report.stages[0].metrics["recall@1"] == 1.0
    assert result.report.provenance.repo_path == str(repo.resolve())


def test_pipeline_matches_retrieval_runner_metrics(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(repository=repo, questions=questions)
    expected = RetrievalRunner().run(
        config.to_spec(tmp_path / "direct"),
        FakeProvider(),
    )

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
    )

    assert result.report.stages[0].metrics == expected.metrics
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_pipeline.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'deepwiki_bench.pipeline'`.

- [ ] **Step 3: Implement `run_config.py` and `pipeline.py`**

`RunConfig.__post_init__` validates: known stages only; first stage is `retrieve`; `retrieve` requires `questions`; positive budgets and cutoffs. `to_spec` returns a `RunSpec` with `out_dir=out_dir`, `report=False`, and the same provider/model/chunker/corpus/query fields.

`run_pipeline`:

1. Call `RetrievalRunner().run(config.to_spec(workspace), provider)` and time it with `perf_counter_ns`.
2. Build a `StageReport` from `RunResult.metrics`, `intervals`, `per_query`, `usage.model_dump()`, duration, and `details={"files": ..., "chunks": ...}`.
3. Build `BenchmarkReport` with `capture_code_provenance()`, `capture_input_provenance()` (wrap the config in a small object exposing `repo`, `questions`, `out_dir`), `run_id=runio.utc_stamp()`, config fields, and generated limitations.
4. Limitations must include the query count, the confidence level, the corpus file/chunk counts, and "one repository; synthetic queries".
5. Return `PipelineResult(report=report, stages=tuple(stages))`.

Do not create the temporary directory in this function; the caller owns it.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_pipeline.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add bench/deepwiki_bench/run_config.py bench/deepwiki_bench/pipeline.py bench/tests/test_pipeline.py
git commit -m "feat(bench): add linear run pipeline"
```

---

### Task 4: `run` command with retrieval and summary

**Files:**
- Create: `bench/deepwiki_bench_cli/cli_run.py`
- Modify: `bench/deepwiki_bench_cli/cli.py` to register `cli_run` and stop registering the old recipe `run` command.
- Test: `bench/tests/test_cli_run.py`

**Interfaces:**
- Consumes: `RunConfig`, `run_pipeline`, `format_summary`, `summary_payload`.
- Produces: `deepwiki-bench run --repo PATH --questions PATH --stages retrieve [--dry-run] [--yes]`.

- [ ] **Step 1: Write the failing tests**

Create `bench/tests/test_cli_run.py` with a `CliRunner` test that monkeypatches `deepwiki_bench_cli.cli_run.run_pipeline` to return a `PipelineResult` containing one `StageReport` (metrics `recall@5=1.0`). Assert:

```python
result = runner.invoke(cli, ["run", "--repo", str(repo), "--questions", str(questions), "--yes"])
assert result.exit_code == 0
assert "retrieve |" in result.output
assert len(result.output.strip().splitlines()) == 1
assert list(Path.cwd().iterdir()) == []  # use an isolated cwd/tmp_path
```

Also assert `run --help` lists `--output`, `--quiet`, `--json`, `--stages`, and `--dry-run`.

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_cli_run.py -q`
Expected: FAIL because `run` is still the old recipe command and does not accept these options.

- [ ] **Step 3: Implement `cli_run.py` and wire it**

Follow the registration pattern in `cli_retrieve.py`: receive the shared Click helpers, build `RunConfig`, create a provider with `build_embedding_provider`, require credentials and confirmation for live work, and call `run_pipeline` inside `tempfile.TemporaryDirectory(prefix="deepwiki-bench-")`.

For this task, support only the `retrieve` stage. Reject any other stage with exit code 2 and a message naming the unsupported stage. `--dry-run` prepares retrieval and prints one `dry-run` summary line; it must not call the provider or write files.

In `cli.py`, import `register_run_command` and register it; remove the `register_recipe_command` call so the command name `run` is not duplicated. Leave `cli_recipe.py` in place until Task 9.

- [ ] **Step 4: Run the test to verify it passes**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_cli_run.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add bench/deepwiki_bench_cli/cli_run.py bench/deepwiki_bench_cli/cli.py bench/tests/test_cli_run.py
git commit -m "feat(bench): add run command"
```

---

### Task 5: Optional MyST output contract

**Files:**
- Modify: `bench/deepwiki_bench_cli/cli_run.py`
- Test: `bench/tests/test_cli_run.py`

**Interfaces:**
- Consumes: `render_myst`, `write_report`, `format_summary`, `summary_payload`.
- Produces: `--output PATH`, `--output -`, `--quiet`, `--json` behavior.

- [ ] **Step 1: Write the failing tests**

Add tests to `bench/tests/test_cli_run.py`:

```python
def test_default_writes_no_files(runner, tmp_path, monkeypatch): ...
def test_output_writes_exactly_one_myst_file(runner, tmp_path, monkeypatch): ...
def test_output_dash_prints_report_only(runner, tmp_path, monkeypatch): ...
def test_quiet_suppresses_stdout(runner, tmp_path, monkeypatch): ...
def test_json_is_summary_only(runner, tmp_path, monkeypatch): ...
def test_quiet_with_output_dash_is_usage_error(runner, tmp_path, monkeypatch): ...
def test_json_with_output_dash_is_usage_error(runner, tmp_path, monkeypatch): ...
def test_failure_writes_no_report(runner, tmp_path, monkeypatch): ...
```

Use a fake `PipelineResult` with a minimal `BenchmarkReport`. For `--output`, assert the file exists, contains `## Machine-readable summary`, and the output directory contains only that file. For `--output -`, assert the report text is printed and no summary line appears. For failure, monkeypatch `run_pipeline` to raise `RuntimeError` and assert the output path does not exist.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_cli_run.py -q`
Expected: FAIL because the options are not implemented.

- [ ] **Step 3: Implement the output contract**

In `cli_run.py`:

1. After `run_pipeline`, render `text = render_myst(result.report)` only when `--output` is present.
2. If `--output -`: reject `--quiet` and `--json` with exit 2; print `text` and nothing else.
3. If `--output PATH`: write with `write_report`; print the summary with `report PATH` appended to the final line.
4. If no output: print `format_summary(result.stages)`; `--quiet` prints nothing; `--json` prints `json.dumps(summary_payload(result.stages))`.
5. On any exception from `run_pipeline`, raise a Click error; do not write a report.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_cli_run.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add bench/deepwiki_bench_cli/cli_run.py bench/tests/test_cli_run.py
git commit -m "feat(bench): add optional MyST report output"
```

---

### Task 5A: Contract review gate

**Scope:** Tasks 1–5. This is a review-only gate, not a feature task.

**Files:**
- Create: `.superpowers/sdd/2026-12-08-bench-output-contract-implementation.myst/phase-1-review.md` (workspace artifact; not committed)

- [ ] **Step 1: Dispatch a fresh reviewer**

Review the phase diff from `566b5b6` to `HEAD` against the Task 1–5 briefs. The reviewer must return spec-compliance and quality verdicts.

- [ ] **Step 2: Check the contract surface**

Verify: the report renderer is pure and the machine-readable block is valid; `summary_payload` is JSON-safe; `RunConfig` and `run_pipeline` match their interfaces; the default `run` writes no files; `--output PATH` writes exactly one file; `--output -` prints the report only; `--quiet`/`--json` behave as specified; the two `--output -` conflicts exit 2.

- [ ] **Step 3: Fix Critical/Important findings**

Fix findings natively, add focused tests, and commit with a conventional subject. Record Minor findings in the ledger for the final review.

- [ ] **Step 4: Re-run and ledger**

Run the focused tests plus the bench suite. Record the gate result in the ledger.

---

### Task 6: Rerank stage

**Files:**
- Modify: `bench/deepwiki_bench/pipeline.py`, `bench/deepwiki_bench/run_config.py`, `bench/deepwiki_bench_cli/cli_run.py`
- Test: `bench/tests/test_pipeline_rerank.py`

**Interfaces:**
- Consumes: `RerankRunner`, `RerankResult`.
- Produces: `RunConfig` rerank fields, `run_pipeline(..., reranker=...)`, stage name `rerank`.

- [ ] **Step 1: Write the failing test**

Create `bench/tests/test_pipeline_rerank.py`. Reuse the fixture from `test_retrieval_runner.py` to create a parent run with `queries.jsonl` and `ranked.jsonl`, or run the pipeline with a fake retrieval runner that writes those files. Use a fake reranker:

```python
class FakeReranker:
    requests = 1
    input_tokens = 10

    def rank(self, query, candidates, *, top_k):
        return list(reversed(range(min(top_k, len(candidates)))))
```

Assert the pipeline result has stages `("retrieve", "rerank")`, the rerank stage metrics contain `recall@5`, and `details["baseline"]["recall@5"]` is the retrieval value.

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_pipeline_rerank.py -q`
Expected: FAIL because the pipeline rejects or ignores the `rerank` stage.

- [ ] **Step 3: Implement the rerank stage**

In `run_pipeline`, after retrieval, if `"rerank"` is in `config.stages`, call `RerankRunner().run(retrieval.run_dir, out_dir=workspace, model=config.rerank_model, top_k=config.rerank_top_n, reranker=reranker)`. Time it, build a `StageReport` from `RerankResult.metrics`, `intervals`, `per_query`, `usage`, and `details={"baseline": {"recall@5": retrieval.metrics.get("recall@5")}}`. Update the current ranked directory to the rerank child directory for later stages.

In `cli_run.py`, build `LiveReranker(model=config.rerank_model)` when the stage is present, and require `VOYAGE_API_KEY`.

- [ ] **Step 4: Run the test to verify it passes**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_pipeline_rerank.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add bench/deepwiki_bench/pipeline.py bench/deepwiki_bench/run_config.py bench/deepwiki_bench_cli/cli_run.py bench/tests/test_pipeline_rerank.py
git commit -m "feat(bench): add rerank stage"
```

---

### Task 7: Purity stage

**Files:**
- Modify: `bench/deepwiki_bench/pipeline.py`, `bench/deepwiki_bench/run_config.py`, `bench/deepwiki_bench_cli/cli_run.py`
- Test: `bench/tests/test_pipeline_purity.py`

**Interfaces:**
- Consumes: `PurityRunner`, `PurityResult`.
- Produces: stage name `purity`.

- [ ] **Step 1: Write the failing test**

Create a parent retrieval run fixture, run the pipeline with `stages=("retrieve", "purity")`, and assert the purity stage metrics include `hit_line_purity@5` and `coverage@5`. Assert no provider calls occur for purity.

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_pipeline_purity.py -q`
Expected: FAIL because `purity` is not a supported stage.

- [ ] **Step 3: Implement the purity stage**

If `"purity"` is in `config.stages`, call `PurityRunner().run(ranked_dir, out_dir=workspace, k_values=config.k_values)`. Build a `StageReport` from `PurityResult`. Purity is offline and needs no provider or key.

- [ ] **Step 4: Run the test to verify it passes**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_pipeline_purity.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add bench/deepwiki_bench/pipeline.py bench/deepwiki_bench/run_config.py bench/deepwiki_bench_cli/cli_run.py bench/tests/test_pipeline_purity.py
git commit -m "feat(bench): add purity stage"
```

---

### Task 8: Generate stage

**Files:**
- Modify: `bench/deepwiki_bench/pipeline.py`, `bench/deepwiki_bench/run_config.py`, `bench/deepwiki_bench_cli/cli_run.py`
- Test: `bench/tests/test_pipeline_generate.py`

**Interfaces:**
- Consumes: `GenerateRunner`, `GenerateResult`.
- Produces: stage name `generate`.

- [ ] **Step 1: Write the failing test**

Create a small repo with a `.rs` file, a retrieval parent run, and a fake generator that returns `lib.rs:1`. Run the pipeline with `stages=("retrieve", "generate")` and assert the generate stage metrics include `citation_validity` and `citation_presence`.

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_pipeline_generate.py -q`
Expected: FAIL because `generate` is not a supported stage.

- [ ] **Step 3: Implement the generate stage**

If `"generate"` is in `config.stages`, call `GenerateRunner().run(ranked_dir, out_dir=workspace, generator=generator, modules=config.generate_modules)`. Build a `StageReport` from `GenerateResult`. In `cli_run.py`, build `LiveGenerator(model=config.generate_model)` and require `OPENAI_API_KEY`.

- [ ] **Step 4: Run the test to verify it passes**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_pipeline_generate.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add bench/deepwiki_bench/pipeline.py bench/deepwiki_bench/run_config.py bench/deepwiki_bench_cli/cli_run.py bench/tests/test_pipeline_generate.py
git commit -m "feat(bench): add generate stage"
```

---

### Task 8A: Stage review gate

**Scope:** Tasks 6–8. This is a review-only gate, not a feature task.

**Files:**
- Create: `.superpowers/sdd/2026-12-08-bench-output-contract-implementation.myst/phase-2-review.md` (workspace artifact; not committed)

- [ ] **Step 1: Dispatch a fresh reviewer**

Review the phase diff from `10032e0` to `HEAD` against the Task 6–8 briefs.

- [ ] **Step 2: Check the stage surface**

Verify: rerank/purity/generate use the correct parent run; stage metrics match the evaluators; the report has one section per stage; offline purity makes no provider call; generation uses the injected generator; stage order is deterministic.

- [ ] **Step 3: Fix Critical/Important findings**

Fix findings natively, add focused tests, and commit. Record Minor findings in the ledger.

- [ ] **Step 4: Re-run and ledger**

Run the focused stage tests plus the bench suite. Record the gate result.

---

### Task 9: Retire the results hierarchy and old CLI commands

**Files:**
- Delete: `bench/deepwiki_bench/results.py`, `results_catalog.py`, `results_models.py`, `results_publish.py`, `results_render.py`, `results_store.py`, `results_transactions.py`
- Delete: `bench/deepwiki_bench_cli/cli_results.py`, `cli_runs.py`, `cli_report.py`, `cli_evaluation.py`, `cli_postprocess.py`, `cli_recipe.py`, `cli_retrieve.py`
- Delete: `bench/tests/test_results.py`
- Modify: `bench/deepwiki_bench_cli/cli.py` (remove imports/registrations), `bench/tests/test_cli.py`, `bench/tests/test_cli_entrypoint.py`
- Test: updated CLI help assertions.

**Interfaces:**
- Produces: `deepwiki-bench --help` lists `run`, `scan`, `chunks`, `questions`, `doctor`, `config`, `inspect`, `init`, `completion`; it does not list `retrieve`, `rerank`, `purity`, `generate`, `runs`, `report`, `results`, or `compare` (deferred).

- [ ] **Step 1: Write the failing tests**

Update `bench/tests/test_cli.py` to assert the removed commands are absent from `--help` and the retained commands are present. Update `test_cli_entrypoint.py` if it references removed commands.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_cli.py bench/tests/test_cli_entrypoint.py -q`
Expected: FAIL because the old commands are still registered.

- [ ] **Step 3: Delete the files and update `cli.py`**

Remove the imports and `register_*` calls for the deleted modules. Keep `cli_inspect`, `cli_corpus`, `cli_questions`, `cli_environment`, `cli_bootstrap`, and `cli_run`. `compare` is deferred: remove it from the active surface and from the help assertion.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_cli.py bench/tests/test_cli_entrypoint.py -q`
Expected: PASS.

- [ ] **Step 5: Static check for stale imports**

Run: `sg -p 'from deepwiki_bench.results import $$$' -l python bench` and `sg -p 'from deepwiki_bench_cli.cli_results import $$$' -l python bench`.
Expected: no matches. Run `ruff check bench/deepwiki_bench bench/deepwiki_bench_cli`; fix new errors only.

- [ ] **Step 6: Commit**

```bash
git add -A bench/deepwiki_bench bench/deepwiki_bench_cli bench/tests
git commit -m "refactor(bench): retire results hierarchy and legacy commands"
```

---

### Task 10: Retire the observability exporter and extra

**Files:**
- Delete: `bench/deepwiki_bench/langfuse_export.py`
- Delete: `bench/tests/test_langfuse_bench_run.py`, `bench/tests/test_langfuse_promotion_gate.py`
- Delete: `scripts/langfuse_bench_compare.py`, `scripts/langfuse_bench_replicate_compare.py`, `scripts/langfuse_bench_run.py`, `scripts/langfuse_bench_stability.py`, `scripts/langfuse_task_trace.py`
- Modify: `bench/pyproject.toml` (remove the `observability` extra), `bench/uv.lock` (run `uv lock --project bench`)
- Modify/archive: `docs/langfuse-observability.myst.md`, `docs/plans/langfuse-*.myst.md`, references in `README.md`, `docs/CHANGELOG.myst.md`, `docs/plans/agentic-loop-friction-remediation-plan.myst.md`
- Create: `bench/tests/test_packaging.py`

**Interfaces:**
- Produces: no active Python import of the removed exporter; `bench` installs without the observability extra.

- [ ] **Step 1: Write the failing check**

Add or update a test that asserts `bench/pyproject.toml` has no `observability` extra and that `bench/deepwiki_bench` has no module named `langfuse_export`. A simple import check is enough:

```python
def test_observability_extra_is_removed():
    import tomllib
    from pathlib import Path
    data = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert "observability" not in data["project"].get("optional-dependencies", {})
```

- [ ] **Step 2: Run the check to verify it fails**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_packaging.py -q`
Expected: FAIL because the extra still exists.

- [ ] **Step 3: Delete the files, remove the extra, and relock**

Run `uv lock --project bench`. Move the active observability guide and the Langfuse plan files to `docs/archive/plans/` (preserve history), and remove references from the active docs. Do not rewrite changelog history.

- [ ] **Step 4: Run the check and the full bench tests**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests -q`
Expected: PASS. Run `rg -i "langfuse" bench scripts` and expect no matches outside tests that assert removal.

- [ ] **Step 5: Commit**

```bash
git add -A bench scripts docs
git commit -m "refactor(bench): drop observability exporter"
```

---

### Task 11: Retire the workflow graph and legacy modules

**Files:**
- Delete: `bench/deepwiki_bench/workflow.py`, `workflow_execution.py`, `workflow_graph.py`, `workflow_node_support.py`, `workflow_nodes.py`, `workflow_preparation.py`, `workflow_types.py`, `recipes.py`, `cache_compat.py`, `legacy.py`
- Delete: `bench/tests/test_workflow.py`, `test_recipes.py`, `test_legacy_wrappers.py`, `test_cache_compat.py`
- Modify: any remaining imports in `bench/deepwiki_bench` and `bench/deepwiki_bench_cli`

**Interfaces:**
- Produces: the bench has one linear pipeline and no workflow graph or legacy cache readers.

- [ ] **Step 1: Write the failing import check**

Add `bench/tests/test_no_legacy_modules.py`:

```python
from pathlib import Path


def test_legacy_modules_are_gone():
    package = Path(__file__).parents[1] / "deepwiki_bench"
    for name in ("workflow.py", "recipes.py", "legacy.py"):
        assert not (package / name).exists()
```

- [ ] **Step 2: Run the check to verify it fails**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests/test_no_legacy_modules.py -q`
Expected: FAIL because the modules still exist.

- [ ] **Step 3: Delete the files and update imports**

Remove the modules and their tests. Update `cli.py` and any remaining modules that import them. Do not delete `runio.py`; the runners still use it as internal scratch in this plan.

- [ ] **Step 4: Run the tests and static checks**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests -q`
Run: `sg -p 'from deepwiki_bench.workflow import $$$' -l python bench` and `sg -p 'from deepwiki_bench.recipes import $$$' -l python bench`.
Expected: PASS and no matches.

- [ ] **Step 5: Commit**

```bash
git add -A bench
git commit -m "refactor(bench): retire workflow graph and legacy modules"
```

---

### Task 11A: Removal review gate

**Scope:** Tasks 9–11. This is a review-only gate, not a feature task.

**Files:**
- Create: `.superpowers/sdd/2026-12-08-bench-output-contract-implementation.myst/phase-3-review.md` (workspace artifact; not committed)

- [ ] **Step 1: Dispatch a fresh reviewer**

Review the phase diff from the Task 8 gate head to `HEAD` against the Task 9–11 briefs.

- [ ] **Step 2: Check the removal surface**

Verify: the CLI help lists only the retained commands; no imports of `results*`, `workflow*`, `recipes`, `legacy`, or the observability exporter remain; `codemap --deps` and `ast-grep` show no stale edges; packaging no longer has the observability extra; active docs no longer reference the removed exporter.

- [ ] **Step 3: Fix Critical/Important findings**

Fix findings natively, add focused tests, and commit. Record Minor findings in the ledger.

- [ ] **Step 4: Re-run and ledger**

Run the full bench suite and the docs checks. Record the gate result.

---

### Task 12: Accept ADR-0005 and update documentation

**Files:**
- Modify: `docs/ADR/0005-benchmark-output-contract.myst.md` (status `Accepted`; sync the open questions with the interface design)
- Modify: `docs/ADR/AGENTS.md` (ADR-0005 accepted)
- Modify: `docs/plans/2026-12-08-bench-interface-design.myst.md` (mark implemented)
- Regenerate: `docs/llms.txt`, `docs/llms-full.txt`

- [ ] **Step 1: Update the ADR and design status**

Set ADR-0005 to `Accepted`. Update its open questions to the decisions already made: per-stage summary, `--output -`, usage errors for `--quiet`/`--json` with `--output -`, and the machine-readable block. Mark the interface design as implemented and note any deferred items (internal runner persistence, optional tracker).

- [ ] **Step 2: Regenerate and verify docs**

Run:

```bash
python scripts/generate_llms_txt.py
moon run docs:test-hygiene
moon run docs:check-generated
moon run docs:build
```

Expected: all pass.

- [ ] **Step 3: Commit**

```bash
git add docs
git commit -m "docs(bench): accept ADR 0005"
```

---

### Task 13: Final verification

- [ ] **Step 1: Run the bench suite**

Run: `uv run --project bench --locked --extra test python -m pytest bench/tests -q`
Expected: PASS.

- [ ] **Step 2: Run the repository gate**

Run: `prek run --all-files`
Expected: PASS.

- [ ] **Step 3: Run the local checks**

Run: `moon run root:local-checks`
Expected: PASS.

- [ ] **Step 4: Run static analysis on the new modules**

Run:

```bash
ruff check bench/deepwiki_bench/report.py bench/deepwiki_bench/pipeline.py bench/deepwiki_bench/run_config.py bench/deepwiki_bench_cli/cli_run.py bench/deepwiki_bench_cli/summary.py
ty check bench/deepwiki_bench/report.py bench/deepwiki_bench/pipeline.py bench/deepwiki_bench/run_config.py bench/deepwiki_bench_cli/cli_run.py bench/deepwiki_bench_cli/summary.py
basedpyright bench/deepwiki_bench/report.py bench/deepwiki_bench/pipeline.py bench/deepwiki_bench/run_config.py bench/deepwiki_bench_cli/cli_run.py bench/deepwiki_bench_cli/summary.py
mypy --ignore-missing-imports bench/deepwiki_bench/report.py bench/deepwiki_bench/pipeline.py bench/deepwiki_bench/run_config.py
```

Expected: no errors attributable to the new files. Fix new errors; record any pre-existing errors in imported modules and do not expand scope.

- [ ] **Step 5: Verify no stale references**

Run:

```bash
sg -p 'from deepwiki_bench.results import $$$' -l python bench
sg -p 'from deepwiki_bench.workflow import $$$' -l python bench
sg -p 'from deepwiki_bench.langfuse_export import $$$' -l python bench
rg -i "langfuse" bench scripts
```

Expected: no matches outside the archived docs and the removal test.

- [ ] **Step 6: Commit any final fixes**

```bash
git add -A
git commit -m "test(bench): verify output contract"
```

---

### Task 14: Final whole-branch review

**Status:** Abandoned — plan marked Stale; ADR-0005 accepted via PR #85. No whole-branch review performed.

- [ ] **Step 1: Dispatch a fresh reviewer**

Review the full branch diff from `566b5b6` to `HEAD` against ADR-0005 and this plan. The reviewer must return spec-compliance and quality verdicts.

- [ ] **Step 2: Check the merge gate**

Verify: one optional MyST report at the caller path; one summary line per stage by default; no results hierarchy or tracker; no stale imports or help entries; all tests and docs checks pass; static analysis on the new modules is clean.

- [ ] **Step 3: Fix Critical/Important findings**

Fix findings natively, add focused tests, and commit. Record Minor findings in the ledger and decide whether they block merge.

- [ ] **Step 4: Ledger the final gate**

Record the final review verdict and the commit range.

---

## Self-Review

- **Spec coverage:** Task 1 covers the report schema; Task 2 covers per-stage summaries; Tasks 3–5 cover the pipeline and output contract; Tasks 6–8 cover the stages; Tasks 9–11 remove the superseded surfaces; Task 12 accepts the ADR; Task 13 verifies; Tasks 5A, 8A, 11A, and 14 gate the phases. ADR-0005 invariants 1–8 map to Tasks 4–5 and 9–11.
- **Type consistency:** `StageReport`, `BenchmarkReport`, `ReportProvenance`, `RunConfig`, and `PipelineResult` are defined in Tasks 1 and 3 and reused with the same names throughout.
- **Review Focus:** The tests in Tasks 4, 5, 9, 10, and 13 pin the no-files, exact-output, no-mixed-stdout, no-partial-report, metric-equality, and no-stale-reference cases.
- **Proportion:** The plan specifies interfaces and tests; implementation bodies are left to the executor except where the spec fixes the contract.
- **Deferred:** The runners still use `runio` internally for temporary scratch. Removing that persistence is a separate refactor; it does not change the output contract. An optional local tracker is also deferred and requires separate approval.
