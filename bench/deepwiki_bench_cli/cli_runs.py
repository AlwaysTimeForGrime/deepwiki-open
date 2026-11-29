"""Click commands for browsing and deleting benchmark runs."""

from __future__ import annotations

import logging
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
from rich.table import Table
from rich.text import Text

from deepwiki_bench import runio
from deepwiki_bench_cli import cli_render


def register_run_commands(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    resolve_run_dir: Callable[..., Path],
    fmt: Callable[..., str],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach the runs command group to the main CLI."""

    @cli.group()
    def runs() -> None:
        """List, show, and locate runs."""

    @runs.command("list")
    @common_options
    @click.option("--limit", type=int, default=20)
    @click.option("--recipe", default=None)
    @click.pass_context
    def runs_list(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        limit: int,
        recipe: str | None,
    ) -> None:
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        rows: list[dict[str, Any]] = []
        for run_dir in runio.list_run_dirs(settings.runs_dir)[:limit]:
            try:
                manifest = runio.load_manifest(run_dir)
            except Exception:
                logging.getLogger(__name__).debug(
                    "Cannot load run %s", run_dir, exc_info=True
                )
                continue
            if recipe and manifest.get("recipe") != recipe:
                continue
            metrics = manifest.get("metrics", {})
            headline = ""
            if isinstance(metrics, dict) and metrics:
                name = next(
                    (key for key in ("recall@5", "mrr") if key in metrics),
                    next(iter(metrics)),
                )
                headline = f"{name}={float(metrics[name]):.3f}"
            rows.append(
                {
                    "run_id": manifest.get("run_id", run_dir.name),
                    "recipe": manifest.get("recipe", ""),
                    "created_at": manifest.get("created_at", ""),
                    "repo": Path(str(manifest.get("repo", {}).get("path", ""))).name,
                    "model": manifest.get("provider", {}).get("model", ""),
                    "headline": headline,
                    "status": manifest.get("status", ""),
                }
            )
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("runs list", "succeeded", data={"runs": rows}))
        else:
            cli_render.runs_table(rows, plain=settings.plain)

    @runs.command("show")
    @common_options
    @click.argument("run")
    @click.pass_context
    def runs_show(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        run: str,
    ) -> None:
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        try:
            manifest = runio.load_manifest(
                settings.runs_dir / run if not Path(run).exists() else run
            )
        except Exception as exc:
            raise cli_error(
                f"cannot read run: {exc}", code="validation_error", exit_code=2
            ) from exc
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(
                envelope(
                    "runs show",
                    "succeeded",
                    run_id=manifest.get("run_id"),
                    data=manifest,
                )
            )
            return
        table = Table(
            box=cli_render.ASCII if settings.plain else cli_render.ROUNDED,
            border_style="cyan",
            header_style="bold cyan",
        )
        table.add_column("field")
        table.add_column("value")
        for key in ("run_id", "recipe", "status", "created_at", "config_digest"):
            table.add_row(key, str(manifest.get(key, "")))
        for section in ("repo", "queries", "chunking", "provider", "usage"):
            value = manifest.get(section, {})
            if isinstance(value, dict):
                for key, item in value.items():
                    table.add_row(f"{section}.{key}", str(item))
        cli_render.console(plain=settings.plain).print(table)
        metrics = manifest.get("metrics", {})
        if isinstance(metrics, dict) and metrics:
            cli_render.results(
                metrics={key: float(value) for key, value in metrics.items()},
                intervals={
                    key: tuple(value)
                    for key, value in manifest.get("intervals", {}).items()
                },
                baseline={},
                explain=False,
                plain=settings.plain,
            )
        artifacts = manifest.get("artifacts", [])
        if isinstance(artifacts, list) and artifacts:
            table = Table(
                box=cli_render.ASCII if settings.plain else cli_render.ROUNDED,
                border_style="dim",
                header_style="bold",
            )
            table.add_column("artifact")
            table.add_column("bytes", justify="right")
            for item in artifacts:
                table.add_row(
                    str(item.get("name", "")), f"{int(item.get('bytes', 0)):,}"
                )
            cli_render.console(plain=settings.plain).print(table)

    @runs.command("path")
    @click.argument("run")
    @click.pass_context
    def runs_path(ctx: click.Context, run: str) -> None:
        settings = ctx.obj
        path = Path(run)
        if not path.exists():
            path = settings.runs_dir / run
        click.echo(str(path.resolve()))

    @runs.command("delete")
    @common_options
    @click.argument("run")
    @click.pass_context
    def runs_delete(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        run: str,
    ) -> None:
        """Delete a run directory."""
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        run_dir = resolve_run_dir(settings, run)
        if not settings.yes:
            if settings.no_input or not sys.stdin.isatty():
                raise cli_error(
                    "delete requires confirmation.",
                    hint="Pass --yes to delete non-interactively.",
                    code="consent_required",
                    exit_code=3,
                )
            if not click.confirm(f"Delete {run_dir}?", default=False, err=True):
                raise cli_error("cancelled.", code="cancelled", exit_code=3)
        shutil.rmtree(run_dir)
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(
                envelope("runs delete", "succeeded", data={"deleted": str(run_dir)})
            )
        else:
            cli_render.console(plain=settings.plain).print(
                Text(f"deleted {run_dir}", style="green")
            )
