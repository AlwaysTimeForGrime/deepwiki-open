"""Tests for the linear ``run`` command."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner
from deepwiki_bench.pipeline import PipelineResult
from deepwiki_bench.report import BenchmarkReport, ReportProvenance, StageReport
from deepwiki_bench_cli import cli_run
from deepwiki_bench_cli.cli import cli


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


def _pipeline_result(repo: Path, stages: tuple[StageReport, ...]) -> PipelineResult:
    report = BenchmarkReport(
        title="test",
        run_id="test-run",
        provenance=ReportProvenance(
            repo_path=str(repo),
            repo_revision=None,
            repo_dirty=None,
            questions_digest=None,
            bench_version="0.0.0",
            python_version="3.13",
            generated_at="2026-12-08T00:00:00+00:00",
        ),
        config={},
        stages=stages,
        limitations=(),
    )
    return PipelineResult(report=report, stages=stages)


def _patch_pipeline(
    monkeypatch, repo: Path, stages: tuple[StageReport, ...]
) -> PipelineResult:
    result = _pipeline_result(repo, stages)

    def fake_run_pipeline(config, *, workspace, provider, **kwargs):
        assert workspace.is_dir()
        return result

    monkeypatch.setattr(cli_run, "run_pipeline", fake_run_pipeline)
    return result


def test_run_prints_one_summary_line_and_writes_no_files(tmp_path: Path, monkeypatch) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 1.0}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path) as cwd:
        result = runner.invoke(
            cli,
            ["run", "--repo", str(repo), "--questions", str(questions), "--yes"],
        )

        assert result.exit_code == 0, result.output
        assert "retrieve |" in result.output
        assert len(result.output.strip().splitlines()) == 1
        assert list(Path(cwd).iterdir()) == []


def test_run_help_lists_output_contract_options() -> None:
    result = CliRunner().invoke(cli, ["run", "--help"])

    assert result.exit_code == 0, result.output
    for option in ("--output", "--quiet", "--json", "--stages", "--dry-run"):
        assert option in result.output


def test_run_dry_run_prepares_without_provider_or_files(tmp_path: Path, monkeypatch) -> None:
    repo, questions = _fixture(tmp_path)

    def unexpected(*args, **kwargs):
        raise AssertionError("dry-run must not call the provider or the pipeline")

    monkeypatch.setattr(cli_run, "build_embedding_provider", unexpected)
    monkeypatch.setattr(cli_run, "run_pipeline", unexpected)
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path) as cwd:
        result = runner.invoke(
            cli,
            ["run", "--repo", str(repo), "--questions", str(questions), "--dry-run"],
        )

        assert result.exit_code == 0, result.output
        assert result.output.strip().splitlines() == ["dry-run | 0.0s"]
        assert list(Path(cwd).iterdir()) == []


def test_run_rejects_unsupported_stage(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)

    result = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--stages",
            "retrieve,rerank",
            "--dry-run",
        ],
    )

    assert result.exit_code == 2
    assert "rerank" in result.output


def test_run_output_is_not_silently_ignored(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    target = tmp_path / "report.myst.md"

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            [
                "run",
                "--repo",
                str(repo),
                "--questions",
                str(questions),
                "--dry-run",
                "--output",
                str(target),
            ],
        )

    assert result.exit_code == 2
    assert "not implemented" in result.output
    assert not target.exists()


def test_run_workspace_is_temporary(tmp_path: Path, monkeypatch) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 1.0}),)
    result = _pipeline_result(repo, stages)
    seen: dict[str, Path] = {}

    def fake_run_pipeline(config, *, workspace, provider, **kwargs):
        seen["workspace"] = workspace
        return result

    monkeypatch.setattr(cli_run, "run_pipeline", fake_run_pipeline)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        invoked = runner.invoke(
            cli,
            ["run", "--repo", str(repo), "--questions", str(questions), "--yes"],
        )

    assert invoked.exit_code == 0, invoked.output
    assert seen["workspace"].name.startswith("deepwiki-bench-")
    assert not seen["workspace"].exists()


def test_run_json_encodes_the_summary_without_details(tmp_path: Path, monkeypatch) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (
        StageReport(
            name="retrieve",
            metrics={"recall@5": 1.0},
            per_query={"q1": {"recall@5": 1.0}},
        ),
    )
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["run", "--repo", str(repo), "--questions", str(questions), "--yes", "--json"],
        )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload[0]["stage"] == "retrieve"
    assert payload[0]["metrics"]["recall@5"] == 1.0
    assert "per_query" not in payload[0]


def test_run_quiet_suppresses_stdout(tmp_path: Path, monkeypatch) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 1.0}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["run", "--repo", str(repo), "--questions", str(questions), "--yes", "--quiet"],
        )

    assert result.exit_code == 0, result.output
    assert result.output == ""
