"""Click command for rendering a benchmark run report."""

from __future__ import annotations

import csv
import json
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

from deepwiki_bench import runio
from deepwiki_bench_cli import cli_render


def register_report_command(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    fmt: Callable[..., str],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach the report command to the main CLI."""

    @cli.command("report")
    @common_options
    @click.argument("run")
    @click.option("--out", "out_path", type=click.Path(path_type=str), default=None)
    @click.option("--open", "open_browser", is_flag=True, help="Open in the default browser.")
    @click.pass_context
    def report(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        run: str,
        out_path: str | None,
        open_browser: bool,
    ) -> None:
        """Render an HTML report for a completed run."""
        if format_value is not None:
            raise cli_error("report does not accept --format.", code="usage_error", exit_code=2)
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        run_dir = Path(run)
        if not run_dir.exists():
            run_dir = settings.runs_dir / run
        if not run_dir.is_dir():
            raise cli_error(f"run not found: {run}", code="validation_error", exit_code=2)
        target = Path(out_path) if out_path else run_dir / "report.html"
        if out_path or not target.exists():
            manifest = runio.load_manifest(run_dir)
            metrics_path = run_dir / "metrics.json"
            metrics_payload = (
                json.loads(metrics_path.read_text(encoding="utf-8"))
                if metrics_path.exists()
                else {}
            )
            per_query: dict[str, dict[str, float]] = {}
            per_query_path = run_dir / "per_query.csv"
            if per_query_path.exists():
                with per_query_path.open(encoding="utf-8", newline="") as handle:
                    for row in csv.DictReader(handle):
                        query_id = str(row.pop("query_id"))
                        per_query[query_id] = {
                            key: float(value)
                            for key, value in row.items()
                            if value not in ("", None)
                        }
            query_text: dict[str, str] = {}
            queries_path = run_dir / "queries.jsonl"
            if queries_path.exists():
                for line in queries_path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        record = json.loads(line)
                        query_text[str(record.get("id"))] = str(record.get("text", ""))
            _ = runio.write_report(
                run_dir,
                manifest=manifest,
                metrics=metrics_payload.get("metrics", {}),
                intervals={
                    key: tuple(value)
                    for key, value in metrics_payload.get("intervals", {}).items()
                },
                per_query=per_query,
                query_text=query_text,
                out_path=target,
            )
            if not out_path:
                reference = runio.artifact_ref(run_dir, target)
                artifacts = [
                    item
                    for item in manifest.get("artifacts", [])
                    if item.get("name") != "report.html"
                ]
                artifacts.append(reference)
                manifest["artifacts"] = artifacts
                _ = runio.write_json(run_dir / "manifest.json", manifest)
        if open_browser:
            _ = webbrowser.open(target.resolve().as_uri())
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("report", "succeeded", data={"report": str(target)}))
        else:
            cli_render.console(plain=settings.plain).print(str(target))
