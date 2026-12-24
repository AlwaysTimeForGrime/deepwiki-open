"""CLI contract tests for the tools experiment command."""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from cerberus_bench_cli import cli_experiment
from cerberus_bench_cli.cli import cli


def test_experiment_tools_help_and_options() -> None:
    result = CliRunner().invoke(cli, ["experiment", "tools", "--help"])
    assert result.exit_code == 0, result.output
    for option in (
        "--repo",
        "--queries",
        "--output",
        "--zoekt-indexer",
        "--ast-grep",
        "--codemap",
        "--repowise",
        "--ast-cpu-percent",
    ):
        assert option in result.output


def test_experiment_tools_forwards_paths_and_reports_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    queries = tmp_path / "queries.json"
    queries.write_text("[]", encoding="utf-8")
    output = tmp_path / "out"
    seen: dict[str, object] = {}

    def fake_run(
        repo_arg: Path,
        query_arg: Path,
        output_arg: Path,
        *,
        executables: Mapping[str, str],
        ast_cpu_percent: int,
    ) -> dict[str, list[int] | str]:
        seen.update(
            repo=repo_arg,
            queries=query_arg,
            output=output_arg,
            executables=executables,
            ast_cpu_percent=ast_cpu_percent,
        )
        return {"source_revision": "fixture-rev", "arms": [1]}

    monkeypatch.setattr(cli_experiment, "run_experiment", fake_run)
    result = CliRunner().invoke(
        cli,
        [
            "experiment",
            "tools",
            "--repo",
            str(repo),
            "--queries",
            str(queries),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "arms": 1,
        "report": str(output / "report.json"),
        "source_revision": "fixture-rev",
    }
    assert seen["repo"] == repo
    assert seen["queries"] == queries
    assert seen["output"] == output
    assert seen["executables"] == {
        "zoekt": "zoekt",
        "ast-grep": "ast-grep",
        "codemap": "codemap",
        "repowise": "repowise",
    }
    assert seen["ast_cpu_percent"] == 10
