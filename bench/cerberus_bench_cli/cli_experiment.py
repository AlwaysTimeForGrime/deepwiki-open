"""CLI for running isolated tool-evidence experiments."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import click

# pyrefly: ignore[missing-import]
from cerberus_bench.tool_experiment import run_experiment


def register_experiment_command(cli: click.Group) -> None:
    @cli.group("experiment", help="Run opt-in evidence-tool experiments.")
    def experiment() -> None:
        pass

    @experiment.command("tools", help="Compare evidence tools on a query dataset.")
    @click.option("--repo", type=click.Path(exists=True, file_okay=False, path_type=Path), default=Path(r"C:\Projects\codex\codex-rs"), show_default=True)
    @click.option("--queries", "query_path", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
    @click.option("--output", type=click.Path(path_type=Path), default=None, help="Report directory (default: %TEMP%/cerberus-bench/tool-experiment/<run-id>).")
    @click.option("--zoekt", "zoekt_exe", default="zoekt", show_default=True)
    @click.option("--zoekt-indexer", default=None, help="Optional zoekt-index executable; omitted means unavailable.")
    @click.option("--ast-grep", "ast_exe", default="ast-grep", show_default=True)
    @click.option("--codemap", "codemap_exe", default="codemap", show_default=True)
    @click.option("--repowise", "repowise_exe", default="repowise", show_default=True)
    @click.option("--ast-cpu-percent", type=click.IntRange(1, 100), default=10, show_default=True, help="Hard CPU cap for ast-grep on Windows.")
    def tools(
        repo: Path,
        query_path: Path,
        output: Path | None,
        zoekt_exe: str,
        zoekt_indexer: str | None,
        ast_exe: str,
        codemap_exe: str,
        repowise_exe: str,
        ast_cpu_percent: int,
    ) -> None:
        if output is None:
            output = Path(tempfile.gettempdir()) / "cerberus-bench" / "tool-experiment" / os.urandom(8).hex()
        executables = {"zoekt":zoekt_exe,"ast-grep":ast_exe,"codemap":codemap_exe,"repowise":repowise_exe}
        if zoekt_indexer: executables["zoekt-index"] = zoekt_indexer
        try:
            report = run_experiment(repo, query_path, output, executables=executables, ast_cpu_percent=ast_cpu_percent)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(json.dumps({"report":str(output / "report.json"),"source_revision":report["source_revision"],"arms":len(report["arms"])}, sort_keys=True))
