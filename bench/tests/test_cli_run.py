"""Tests for the linear ``run`` command."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from click.testing import CliRunner
from cerberus_bench.pipeline import PipelineResult
from cerberus_bench.report import BenchmarkReport, ReportProvenance, StageReport
from cerberus_bench_cli import cli_run
from cerberus_bench_cli.cli import cli


class _FakeProvider:
    requests = 1
    input_tokens = 1

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


def _fake_provider(*_args: object, **_kwargs: object) -> _FakeProvider:
    return _FakeProvider()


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
    monkeypatch: pytest.MonkeyPatch, repo: Path, stages: tuple[StageReport, ...]
) -> PipelineResult:
    result = _pipeline_result(repo, stages)

    def fake_run_pipeline(
        config: object, *, workspace: Path, provider: object, **kwargs: object
    ) -> PipelineResult:
        assert workspace.is_dir()
        return result

    monkeypatch.setattr(cli_run, "run_pipeline", fake_run_pipeline)
    return result


def test_run_prints_one_summary_line_and_writes_no_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    for option in (
        "--output",
        "--quiet",
        "--json",
        "--stages",
        "--dry-run",
        "--rerank-model",
        "--rerank-top-n",
        "--generate-model",
        "--generate-modules",
        "--fail-under",
    ):
        assert option in result.output


def test_run_dry_run_prepares_without_provider_or_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)

    def unexpected(*args: object, **kwargs: object) -> None:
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
            "retrieve,bogus",
            "--dry-run",
        ],
    )

    assert result.exit_code == 2
    assert "bogus" in result.output


def test_run_accepts_rerank_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (
        StageReport(name="retrieve", metrics={"recall@5": 1.0}),
        StageReport(name="rerank", metrics={"recall@5": 1.0}),
    )
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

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
                "--stages",
                "retrieve,rerank",
                "--yes",
            ],
        )

    assert result.exit_code == 0, result.output
    assert "rerank" in result.output


def test_run_accepts_purity_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (
        StageReport(name="retrieve", metrics={"recall@5": 1.0}),
        StageReport(name="purity", metrics={"coverage@5": 1.0}),
    )
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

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
                "--stages",
                "retrieve,purity",
                "--yes",
            ],
        )

    assert result.exit_code == 0, result.output
    assert "purity" in result.output


def test_run_accepts_generate_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (
        StageReport(name="retrieve", metrics={"recall@5": 1.0}),
        StageReport(name="generate", metrics={"citation_validity": 1.0}),
    )
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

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
                "--stages",
                "retrieve,generate",
                "--yes",
            ],
        )

    assert result.exit_code == 0, result.output
    assert "generate" in result.output


def test_run_rerank_requires_voyage_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)

    result = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--provider",
            "openai",
            "--stages",
            "retrieve,rerank",
            "--yes",
        ],
    )

    assert result.exit_code == 3, result.output
    assert "VOYAGE_API_KEY" in result.output


def test_run_generate_requires_openai_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    result = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--stages",
            "retrieve,generate",
            "--yes",
        ],
    )

    assert result.exit_code == 3, result.output
    assert "OPENAI_API_KEY" in result.output


def test_run_output_with_dry_run_is_usage_error(tmp_path: Path) -> None:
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
    assert "cannot be used with --dry-run" in result.output
    assert not target.exists()


def test_output_writes_exactly_one_myst_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 1.0}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")
    target = tmp_path / "out" / "report.myst.md"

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
                "--yes",
                "--output",
                str(target),
            ],
        )

        assert result.exit_code == 0, result.output
        assert target.is_file()
        text = target.read_text(encoding="utf-8")
        assert "## Machine-readable summary" in text
        assert "report " + str(target) in result.output
        assert sorted(path.name for path in target.parent.iterdir()) == ["report.myst.md"]


def test_output_dash_prints_report_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 1.0}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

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
                "--yes",
                "--output",
                "-",
            ],
        )

    assert result.exit_code == 0, result.output
    assert result.output.startswith("---\n")
    assert "## Summary" in result.output
    assert "## Machine-readable summary" in result.output


def test_quiet_with_output_dash_is_usage_error(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)

    result = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--output",
            "-",
            "--quiet",
        ],
    )

    assert result.exit_code == 2
    assert "cannot be combined" in result.output


def test_json_with_output_dash_is_usage_error(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)

    result = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--output",
            "-",
            "--json",
        ],
    )

    assert result.exit_code == 2
    assert "cannot be combined" in result.output


def test_failure_writes_no_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    target = tmp_path / "report.myst.md"

    def failing_pipeline(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(cli_run, "run_pipeline", failing_pipeline)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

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
                "--yes",
                "--output",
                str(target),
            ],
        )

    assert result.exit_code == 4
    assert not target.exists()


def test_run_rejects_jsonl_and_csv_formats(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)

    for selected in ("jsonl", "csv"):
        result = CliRunner().invoke(
            cli,
            [
                "run",
                "--repo",
                str(repo),
                "--questions",
                str(questions),
                "--format",
                selected,
                "--dry-run",
            ],
        )

        assert result.exit_code == 2, (selected, result.output)
        assert "not supported by run" in result.output


def test_quiet_with_output_path_writes_file_silently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 1.0}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")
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
                "--yes",
                "--quiet",
                "--output",
                str(target),
            ],
        )

    assert result.exit_code == 0, result.output
    assert result.output == ""
    assert target.is_file()


def test_json_with_output_path_writes_file_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 1.0}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")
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
                "--yes",
                "--json",
                "--output",
                str(target),
            ],
        )

    assert result.exit_code == 0, result.output
    assert target.is_file()
    payload = json.loads(result.output)
    assert payload["stages"][0]["stage"] == "retrieve"
    assert payload["report"] == str(target)


def test_usage_errors_precede_cost_preflight(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    runner = CliRunner()

    format_result = runner.invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--format",
            "jsonl",
            "--model",
            "definitely-not-a-model",
            "--dry-run",
        ],
    )
    assert format_result.exit_code == 2, format_result.output
    assert "not supported by run" in format_result.output

    conflict_result = runner.invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--output",
            "-",
            "--quiet",
            "--model",
            "definitely-not-a-model",
        ],
    )
    assert conflict_result.exit_code == 2, conflict_result.output
    assert "cannot be combined" in conflict_result.output


def test_run_workspace_is_temporary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 1.0}),)
    result = _pipeline_result(repo, stages)
    seen: dict[str, Path] = {}

    def fake_run_pipeline(
        config: object, *, workspace: Path, provider: object, **kwargs: object
    ) -> PipelineResult:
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
    assert seen["workspace"].name.startswith("cerberus-bench-")
    assert not seen["workspace"].exists()


def test_run_json_encodes_the_summary_without_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    assert payload["stages"][0]["stage"] == "retrieve"
    assert payload["stages"][0]["metrics"]["recall@5"] == 1.0
    assert "per_query" not in payload["stages"][0]


def test_run_quiet_suppresses_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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


def test_run_fail_under_gate_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 0.4}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")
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
                "--yes",
                "--fail-under",
                "recall@5=0.5",
                "--output",
                str(target),
            ],
        )

    assert result.exit_code == 1, result.output
    assert "gate failed" in result.output
    assert not target.exists()


def test_run_fail_under_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 0.6}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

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
                "--yes",
                "--fail-under",
                "recall@5=0.5",
            ],
        )

    assert result.exit_code == 0, result.output
    assert "retrieve |" in result.output


def test_run_fail_under_rejects_unknown_metric(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": 0.6}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    result = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--yes",
            "--fail-under",
            "missing=1",
        ],
    )

    assert result.exit_code == 2, result.output
    assert "unknown metric" in result.output


def test_run_fail_under_validates_before_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)

    def unexpected(*args: object, **kwargs: object) -> None:
        raise AssertionError("pipeline must not run for invalid gates")

    monkeypatch.setattr(cli_run, "run_pipeline", unexpected)
    monkeypatch.setattr(cli_run, "build_embedding_provider", unexpected)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    for gate, message in (("recall@5", "invalid --fail-under"), ("recall@5=nan", "finite")):
        result = CliRunner().invoke(
            cli,
            [
                "run",
                "--repo",
                str(repo),
                "--questions",
                str(questions),
                "--yes",
                "--fail-under",
                gate,
            ],
        )
        assert result.exit_code == 2, result.output
        assert message in result.output


def test_run_fail_under_rejects_ambiguous_metric(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (
        StageReport(name="retrieve", metrics={"recall@5": 0.6}),
        StageReport(name="rerank", metrics={"recall@5": 0.6}),
    )
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    ambiguous = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--yes",
            "--fail-under",
            "recall@5=0.5",
        ],
    )
    assert ambiguous.exit_code == 2, ambiguous.output
    assert "ambiguous" in ambiguous.output

    qualified = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--yes",
            "--fail-under",
            "retrieve.recall@5=0.5",
        ],
    )
    assert qualified.exit_code == 0, qualified.output


def test_run_fail_under_rejects_non_finite_metric(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    stages = (StageReport(name="retrieve", metrics={"recall@5": float("nan")}),)
    _patch_pipeline(monkeypatch, repo, stages)
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    result = CliRunner().invoke(
        cli,
        [
            "run",
            "--repo",
            str(repo),
            "--questions",
            str(questions),
            "--yes",
            "--fail-under",
            "recall@5=0.5",
        ],
    )

    assert result.exit_code == 2, result.output
    assert "not finite" in result.output


def test_default_real_pipeline_writes_no_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    monkeypatch.setattr(
        cli_run,
        "build_embedding_provider",
        _fake_provider,
    )
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path) as cwd:
        result = runner.invoke(
            cli,
            ["run", "--repo", str(repo), "--questions", str(questions), "--yes"],
        )

        assert result.exit_code == 0, result.output
        assert list(Path(cwd).iterdir()) == []


def test_output_real_pipeline_writes_one_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, questions = _fixture(tmp_path)
    monkeypatch.setattr(
        cli_run,
        "build_embedding_provider",
        _fake_provider,
    )
    monkeypatch.setenv("VOYAGE_API_KEY", "test-key")
    target = tmp_path / "out" / "report.myst.md"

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
                "--yes",
                "--output",
                str(target),
            ],
        )

        assert result.exit_code == 0, result.output
        assert target.is_file()
        assert sorted(path.name for path in target.parent.iterdir()) == [
            "report.myst.md"
        ]
