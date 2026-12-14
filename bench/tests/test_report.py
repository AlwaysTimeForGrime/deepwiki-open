import json
from pathlib import Path

from cerberus_bench.report import (
    BenchmarkReport,
    QueryInfo,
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
            repo_revision="f67868d050",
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
                query_evidence={"q1": {"rank": 1, "hit": "hit"}},
                usage={"cost_usd": 0.195, "input_tokens": 120000},
                duration_ms=12400,
            ),
            StageReport(
                name="rerank",
                metrics={"recall@5": 0.96, "mrr": 0.898},
                intervals={"recall@5": (0.93, 0.98)},
                per_query={"q1": {"recall@5": 1.0}},
                query_evidence={"q1": {"rank": 1, "hit": "hit"}},
                usage={"cost_usd": 0.02},
                duration_ms=3100,
            ),
        ),
        limitations=("n=100 synthetic queries", "95% bootstrap intervals"),
        queries={
            "q1": QueryInfo(
                query_id="q1",
                text="where is alpha",
                file="lib.rs",
                start_line=2,
                end_line=2,
            )
        },
    )


def test_render_myst_includes_identity_and_stage_metrics() -> None:
    text = render_myst(_report())

    assert text.startswith("---\n")
    assert 'run_id: "20261208T2210Z"' in text
    assert "## Summary" in text
    assert "## Metric definitions" in text
    assert "recall@k" in text
    assert "## Configuration" in text
    assert "## Provenance" in text
    assert "## Stage results" in text
    assert "## Per-query appendix" in text
    assert "## Limitations" in text
    assert "where is alpha" in text
    assert "lib.rs:2-2" in text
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


def test_front_matter_contains_required_keys() -> None:
    text = render_myst(_report())
    front = text.split("---\n", 2)[1]
    keys = {line.split(":", 1)[0] for line in front.splitlines() if ":" in line}

    assert {
        "title",
        "description",
        "date",
        "run_id",
        "repo",
        "revision",
        "dirty",
        "stages",
        "schema_version",
    } <= keys
