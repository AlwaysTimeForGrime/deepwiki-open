from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from deepwiki_bench import results, results_publish, runio


def test_publish_real_function_workflow_preserves_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from deepwiki_bench.workflow import BenchWorkflow, FunctionNode, RunContext

    module = tmp_path / "completion_example.py"
    module.write_text(
        'def run(*, context, params, parent_run_dir, out_dir):\n'
        '    return {"false_completions": 2, "total": 4}\n',
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    workflow = BenchWorkflow(
        name="completion_probe",
        nodes=(FunctionNode(id="evaluate", callable_ref="completion_example:run"),),
    )
    run = workflow.run(RunContext(repo=tmp_path, out_dir=tmp_path / "runs"))
    artifacts = tmp_path / "artifacts"
    published = results.publish_run(
        run.run_dir, root=tmp_path / "catalog", artifact_root=artifacts,
        repo="sample", campaign="safety", experiment="completion", variant="baseline",
    )
    record = json.loads((published / "run.json").read_text(encoding="utf-8"))
    assert record["recipe"] == {"name": "completion_probe"}
    assert datetime.fromisoformat(record["created_at"]) == datetime.fromisoformat(run.started_at)
    assert record["headline"] is None
    assert record["nodes"][0]["node_id"] == "evaluate"
    assert record["artifacts"]["artifact_uri"] == artifacts.resolve().as_uri()
    saved = json.loads((artifacts / "nodes" / "0" / "result.json").read_text(encoding="utf-8"))
    assert saved["result"] == {"false_completions": 2, "total": 4}
    assert "recall@1" not in (published / "INDEX.md").read_text(encoding="utf-8")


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


def test_force_failure_restores_run_artifacts_and_partial_indexes(
    fake_workflow_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench_root = tmp_path / "bench-results"
    args = {
        "root": bench_root,
        "repo": "codex-rs",
        "campaign": "decider-quality",
        "experiment": "packed-vs-pointwise",
        "variant": "voyage-context-4__pplx",
        "run_id": "2026-11-27T1121Z",
    }
    published = results.publish_run(fake_workflow_run, **args)
    original_record = (published / "run.json").read_bytes()
    archived_chunks = bench_root / ".artifacts" / "codex-rs" / "decider-quality" / "packed-vs-pointwise" / "voyage-context-4__pplx" / "2026-11-27T1121Z" / "chunks.jsonl"
    original_chunks = archived_chunks.read_bytes()
    indexes = {p for pattern in ("AGENTS.md", "INDEX.md") for p in bench_root.rglob(pattern)}
    indexes.add(bench_root / "index.json")
    original_indexes = {p: p.read_bytes() for p in indexes if p.is_file()}

    real_index = results_publish.index_results
    fail_once = True

    def partial_then_fail(root: Path, *, check: bool = False):
        nonlocal fail_once
        if fail_once:
            fail_once = False
            (root / "INDEX.md").write_text("partial candidate output\n", encoding="utf-8")
            extra = root / "partial" / "INDEX.md"
            extra.parent.mkdir(parents=True)
            extra.write_text("new index\n", encoding="utf-8")
            raise RuntimeError("simulated index failure")
        return real_index(root, check=check)

    monkeypatch.setattr(results_publish, "index_results", partial_then_fail)
    real_rmtree = results_publish.shutil.rmtree

    def reject_target_deletion(path, *args, **kwargs):
        if Path(path) == published:
            raise OSError("target must be parked, not deleted")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(results_publish.shutil, "rmtree", reject_target_deletion)
    (fake_workflow_run / "chunks.jsonl").write_text('{"chunk": "replacement"}\n', encoding="utf-8")
    with pytest.raises(RuntimeError, match="simulated index failure"):
        results.publish_run(fake_workflow_run, **args, force=True)

    assert (published / "run.json").read_bytes() == original_record
    assert archived_chunks.read_bytes() == original_chunks
    restored = {p for pattern in ("AGENTS.md", "INDEX.md") for p in bench_root.rglob(pattern)}
    restored.add(bench_root / "index.json")
    assert {p for p in restored if p.is_file()} == set(original_indexes)
    assert {p: p.read_bytes() for p in original_indexes} == original_indexes
    assert not (bench_root / "partial" / "INDEX.md").exists()


def test_failed_backup_restore_retains_recovery_copies(
    fake_workflow_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench_root = tmp_path / "bench-results"
    args = {
        "root": bench_root,
        "repo": "codex-rs",
        "campaign": "decider-quality",
        "experiment": "packed-vs-pointwise",
        "variant": "voyage-context-4__pplx",
        "run_id": "2026-11-27T1121Z",
    }
    published = results.publish_run(fake_workflow_run, **args)
    previous_record = (published / "run.json").read_bytes()
    real_replace = results_publish.os.replace

    def fail_index(root: Path, *, check: bool = False):
        raise RuntimeError("simulated index failure")

    def fail_backup_restore(source, destination):
        source_path = Path(source)
        if Path(destination) == published and ".backup-" in source_path.name:
            raise OSError("simulated backup restore failure")
        return real_replace(source, destination)

    monkeypatch.setattr(results_publish, "index_results", fail_index)
    monkeypatch.setattr(results_publish.os, "replace", fail_backup_restore)
    with pytest.raises(RuntimeError, match="simulated index failure") as exc_info:
        results.publish_run(fake_workflow_run, **args, force=True)

    backups = list(tmp_path.glob(".2026-11-27T1121Z.backup-*"))
    parked = list(tmp_path.glob(".runs.failed-*")) + list(tmp_path.glob(".2026-11-27T1121Z.failed-*"))
    assert len(backups) == 1
    assert (backups[0] / "run.json").read_bytes() == previous_record
    assert parked and any("Retained failed run candidate" in note for note in exc_info.value.__notes__)

    # The saved prior run remains intact in the reported backup path for recovery.
    assert (backups[0] / "run.json").read_bytes() == previous_record


def test_failed_first_publish_removes_new_metadata_and_indexes(
    fake_workflow_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench_root = tmp_path / "bench-results"
    real_index = results_publish.index_results
    fail_once = True

    def fail_once_after_index_start(root: Path, *, check: bool = False):
        nonlocal fail_once
        if fail_once:
            fail_once = False
            (root / "INDEX.md").write_text("partial\n", encoding="utf-8")
            raise RuntimeError("simulated index failure")
        return real_index(root, check=check)

    monkeypatch.setattr(results_publish, "index_results", fail_once_after_index_start)
    with pytest.raises(RuntimeError, match="simulated index failure"):
        results.publish_run(
            fake_workflow_run,
            root=bench_root,
            repo="codex-rs",
            campaign="decider-quality",
            experiment="packed-vs-pointwise",
            variant="voyage-context-4__pplx",
        )
    assert not list((bench_root / "codex-rs").rglob("meta.json"))
    assert not list(bench_root.rglob("run.json"))
    assert not (bench_root / "AGENTS.md").exists()
    assert not (bench_root / "INDEX.md").exists()
    assert not (bench_root / "index.json").exists()


def test_relative_artifact_root_is_resolved(
    fake_workflow_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    published = results.publish_run(
        fake_workflow_run,
        root=tmp_path / "bench-results",
        repo="codex-rs",
        campaign="decider-quality",
        experiment="packed-vs-pointwise",
        variant="voyage-context-4__pplx",
        artifact_root=Path("external-artifacts"),
        run_id="2026-11-27T1121Z",
    )
    record = json.loads((published / "run.json").read_text(encoding="utf-8"))
    assert (tmp_path / "external-artifacts" / "chunks.jsonl").is_file()
    assert record["artifacts"]["artifact_uri"].startswith("file:///")


def test_staging_copy_failure_preserves_existing_publication(
    fake_workflow_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench_root = tmp_path / "bench-results"
    args = {
        "root": bench_root,
        "repo": "codex-rs",
        "campaign": "decider-quality",
        "experiment": "packed-vs-pointwise",
        "variant": "voyage-context-4__pplx",
        "run_id": "2026-11-27T1121Z",
    }
    published = results.publish_run(fake_workflow_run, **args)
    original = (published / "run.json").read_bytes()
    real_copy = results_publish.shutil.copy2

    def fail_chunks(source, destination, *args, **kwargs):
        if Path(source).name == "chunks.jsonl":
            raise OSError("simulated staging copy failure")
        return real_copy(source, destination, *args, **kwargs)

    monkeypatch.setattr(results_publish.shutil, "copy2", fail_chunks)
    with pytest.raises(OSError, match="simulated staging copy failure"):
        results.publish_run(fake_workflow_run, **args, force=True)
    assert (published / "run.json").read_bytes() == original
    assert not list(tmp_path.glob(".2026-11-27T1121Z.staging-*"))
    archive_parent = bench_root / ".artifacts" / "codex-rs" / "decider-quality" / "packed-vs-pointwise" / "voyage-context-4__pplx"
    assert not list(archive_parent.glob(".2026-11-27T1121Z.artifacts-staging-*"))
