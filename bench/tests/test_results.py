from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepwiki_bench import results, runio


@pytest.fixture
def fake_workflow_run(tmp_path: Path) -> Path:
    run_dir = tmp_path / "source_run"
    run_dir.mkdir()

    manifest = {
        "status": "succeeded",
        "created_at": "2026-11-27T11:21:33Z",
        "provenance": {
            "revision": "f67868d05034d989bcda1503795039cd7ac8e6a3",
            "dirty": False,
            "tree_digest": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
            "bench_revision": "e55b2c1",
        },
        "input": {"files": 310, "bytes": 5000000, "queries": 40},
        "total_usage": {"requests": 100, "cost_usd": 0.128},
        "node_runs": {
            "ret": {
                "kind": "retrieve",
                "metrics": {"first_line_recall@1": 0.35},
                "usage": {"cost_usd": 0.10},
            },
            "dec": {
                "kind": "decide",
                "metrics": {"first_line_recall@1": 0.675},
                "usage": {"cost_usd": 0.028},
            },
        },
    }
    runio.write_json(run_dir / "manifest.json", manifest)

    # Metrics CSVs
    (run_dir / "ret_metrics.csv").write_text("q,recall\n1,1.0\n", encoding="utf-8")
    (run_dir / "dec_metrics.csv").write_text("q,recall\n1,1.0\n", encoding="utf-8")

    # Raw artifacts
    (run_dir / "chunks.jsonl").write_text('{"chunk": "raw source text"}\n', encoding="utf-8")
    (run_dir / "ranked.jsonl").write_text('{"ranked": "raw ranked text"}\n', encoding="utf-8")
    (run_dir / "decisions.jsonl").write_text('{"decision": "keep"}\n', encoding="utf-8")

    return run_dir


def test_publish_creates_hierarchy_and_records(fake_workflow_run: Path, tmp_path: Path) -> None:
    bench_root = tmp_path / "bench-results"
    published = results.publish_run(
        fake_workflow_run,
        root=bench_root,
        repo="codex-rs",
        campaign="decider-quality",
        experiment="packed-vs-pointwise",
        variant="voyage-context-4__pplx",
        notes="Single live evaluation run.",
    )

    assert published.is_dir()
    assert (published / "run.json").is_file()
    assert (published / "AGENTS.md").is_file()
    assert (published / "INDEX.md").is_file()
    assert (published / "metrics" / "ret_metrics.csv").is_file()

    # Raw heavy artifacts must NOT be committed to the target run dir
    assert not (published / "chunks.jsonl").exists()
    assert not (published / "ranked.jsonl").exists()

    # Small decisions file is preserved
    assert (published / "decisions.jsonl").is_file()

    # Verify run.json content
    record = json.loads((published / "run.json").read_text(encoding="utf-8"))
    assert record["headline"]["metric"] == "dec.first_line_recall@1"
    assert record["headline"]["value"] == 0.675
    assert record["artifacts"]["retention_mode"] == "local_gitignored"

    # Verify INDEX.md computes the real latest run ID rather than literal "latest"
    repo_index = (bench_root / "codex-rs" / "INDEX.md").read_text(encoding="utf-8")
    assert "2026-11-27T1121Z" in repo_index


def test_force_clears_stale_files_and_external_artifact_root(fake_workflow_run: Path, tmp_path: Path) -> None:
    bench_root = tmp_path / "bench-results"
    external_artifacts = tmp_path / "external_artifacts"

    # 1. Publish with external artifact root
    published = results.publish_run(
        fake_workflow_run,
        root=bench_root,
        repo="codex-rs",
        campaign="decider-quality",
        experiment="packed-vs-pointwise",
        variant="voyage-context-4__pplx",
        artifact_root=external_artifacts,
        run_id="2026-11-27T1121Z",
    )
    record = json.loads((published / "run.json").read_text(encoding="utf-8"))
    assert record["artifacts"]["retention_mode"] == "external"
    assert "file://" in record["artifacts"]["artifact_uri"]

    # 2. Add an extra dirty file in the run directory
    dirty_file = published / "leftover_junk.txt"
    dirty_file.write_text("old data", encoding="utf-8")
    assert dirty_file.exists()

    # 3. Republish with --force
    published_again = results.publish_run(
        fake_workflow_run,
        root=bench_root,
        repo="codex-rs",
        campaign="decider-quality",
        experiment="packed-vs-pointwise",
        variant="voyage-context-4__pplx",
        run_id="2026-11-27T1121Z",
        force=True,
    )
    assert not (published_again / "leftover_junk.txt").exists(), "--force should clear old run files"


def test_agents_router_contains_no_tables_or_metrics(fake_workflow_run: Path, tmp_path: Path) -> None:
    bench_root = tmp_path / "bench-results"
    results.publish_run(
        fake_workflow_run,
        root=bench_root,
        repo="codex-rs",
        campaign="decider-quality",
        experiment="packed-vs-pointwise",
        variant="voyage-context-4__pplx",
    )

    for agents_file in bench_root.rglob("AGENTS.md"):
        content = agents_file.read_text(encoding="utf-8")
        assert "| " not in content, f"Table found in {agents_file}"
        assert "0.675" not in content, f"Metric value found in {agents_file}"
        assert "sha256" not in content, f"Hash found in {agents_file}"


def test_index_is_idempotent_and_check_detects_stale(fake_workflow_run: Path, tmp_path: Path) -> None:
    bench_root = tmp_path / "bench-results"
    results.publish_run(
        fake_workflow_run,
        root=bench_root,
        repo="codex-rs",
        campaign="decider-quality",
        experiment="packed-vs-pointwise",
        variant="voyage-context-4__pplx",
    )

    # Immediate check must find 0 stale files
    stale = results.index_results(bench_root, check=True)
    assert stale == ()

    # Tamper with an INDEX.md
    index_file = bench_root / "codex-rs" / "INDEX.md"
    index_file.write_text("stale content\n", encoding="utf-8")

    stale_after = results.index_results(bench_root, check=True)
    assert index_file in stale_after

    # Regenerating restores it
    results.index_results(bench_root, check=False)
    assert results.index_results(bench_root, check=True) == ()


def test_slug_validation_rejects_traversal() -> None:
    with pytest.raises(results.ResultsError):
        results.validate_slug("../evil", field="repo")
    with pytest.raises(results.ResultsError):
        results.validate_slug("has/slash", field="repo")
    with pytest.raises(results.ResultsError):
        results.validate_slug("UppercaseNotAllowed", field="repo")
