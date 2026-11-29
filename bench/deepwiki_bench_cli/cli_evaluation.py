"""Click commands for scoring purity and comparing completed runs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
from rich.table import Table
from rich.text import Text

from deepwiki_bench import runio
from deepwiki_bench.runners.purity import PurityRunner
from deepwiki_bench_cli import cli_render


def _metric_improved(name: str, delta: float) -> bool:
    lowered = name.lower()
    if lowered.startswith(("spill_rate", "unsupported_citations")):
        return delta < 0
    return delta > 0


def register_evaluation_commands(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    resolve_run_dir: Callable[..., Path],
    path: Callable[..., Path | None],
    baseline_path: Callable[..., Path | None],
    check_fail_under: Callable[..., Any],
    fmt: Callable[..., str],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach purity and run-comparison commands to the main CLI."""

    @cli.command()
    @common_options
    @click.argument("run")
    @click.option("--k", "k_values", type=int, multiple=True)
    @click.option("--tokenizer", type=click.Choice(["tiktoken", "whitespace"]), default="tiktoken")
    @click.option("--out", "out_dir", type=click.Path(path_type=str), default=None)
    @click.option("--name", default=None)
    @click.option("--baseline", type=click.Path(path_type=str), default=None)
    @click.option("--fail-under", "fail_under", multiple=True, metavar="METRIC=VALUE")
    @click.pass_context
    def purity(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        run: str,
        k_values: tuple[int, ...],
        tokenizer: str,
        out_dir: str | None,
        name: str | None,
        baseline: str | None,
        fail_under: tuple[str, ...],
    ) -> None:
        """Score chunk purity and coverage from a completed run."""
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        run_dir = resolve_run_dir(settings, run)
        selected_k = k_values or (1, 5, 10)
        try:
            result = PurityRunner().run(
                run_dir,
                out_dir=path(out_dir, Path.cwd()) or settings.runs_dir,
                k_values=selected_k,
                tokenizer=tokenizer,
                name=name,
                baseline=baseline_path(settings, baseline),
            )
        except ValueError as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc

        check_fail_under(fail_under, result.metrics)
        baseline_metrics = {
            key: float(value)
            for key, value in result.manifest.get("baseline", {})
            .get("metrics", {})
            .items()
            if isinstance(value, (int, float))
        }

        if fmt(settings, format_value, json_flag) == "json":
            emit_json(
                envelope(
                    "purity",
                    "succeeded",
                    run_id=result.child_dir.name,
                    data={
                        "parent_run_id": result.manifest.get("parent_run_id"),
                        "metrics": result.metrics,
                        "intervals": {
                            key: list(value) for key, value in result.intervals.items()
                        },
                        "baseline": result.manifest.get("baseline", {}),
                        "artifacts": result.manifest.get("artifacts", []),
                        "run_dir": str(result.child_dir),
                    },
                )
            )
        else:
            cli_render.results(
                metrics=result.metrics,
                intervals=result.intervals,
                baseline=baseline_metrics,
                explain=False,
                plain=settings.plain,
            )
            cli_render.artifacts(
                result.child_dir,
                [str(item["name"]) for item in result.manifest.get("artifacts", [])]
                + ["manifest.json"],
                plain=settings.plain,
            )

    @cli.command("compare")
    @common_options
    @click.argument("run_a")
    @click.argument("run_b")
    @click.option("--metric", "metric_filter", multiple=True)
    @click.option("--fail-if-worse", default=None, metavar="METRIC")
    @click.pass_context
    def compare(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        run_a: str,
        run_b: str,
        metric_filter: tuple[str, ...],
        fail_if_worse: str | None,
    ) -> None:
        """Compare two completed runs."""
        settings = merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
        dir_a = resolve_run_dir(settings, run_a)
        dir_b = resolve_run_dir(settings, run_b)
        manifest_a = runio.load_manifest(dir_a)
        manifest_b = runio.load_manifest(dir_b)
        metrics_a = manifest_a.get("metrics", {})
        metrics_b = manifest_b.get("metrics", {})
        names = [
            name
            for name in metrics_a
            if name in metrics_b and (not metric_filter or name in metric_filter)
        ]
        if metric_filter:
            names = [name for name in metric_filter if name in metrics_a and name in metrics_b]
        compared_metrics = {
            name: {
                "a": float(metrics_a[name]),
                "b": float(metrics_b[name]),
                "delta": float(metrics_b[name] - metrics_a[name]),
            }
            for name in names
        }
        data = {
            "run_a": manifest_a.get("run_id"),
            "run_b": manifest_b.get("run_id"),
            "metrics": compared_metrics,
        }
        if fail_if_worse:
            if fail_if_worse not in compared_metrics:
                raise cli_error(
                    f"cannot gate on unshared metric: {fail_if_worse}",
                    code="usage_error",
                    exit_code=2,
                )
            delta = compared_metrics[fail_if_worse]["delta"]
            if not _metric_improved(fail_if_worse, delta):
                raise cli_error(
                    f"gate failed: {fail_if_worse} moved by {delta:+.3f}",
                    code="gate_failed",
                    exit_code=1,
                )

        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("compare", "succeeded", data=data))
        else:
            table = Table(box=cli_render.ASCII if settings.plain else cli_render.ROUNDED, border_style="cyan", header_style="bold cyan")
            table.add_column("metric")
            table.add_column("A", justify="right")
            table.add_column("B", justify="right")
            table.add_column("delta", justify="right")
            for name in names:
                delta = compared_metrics[name]["delta"]
                style = "green" if delta > 0 else "red" if delta < 0 else "dim"
                table.add_row(
                    name,
                    f"{compared_metrics[name]['a']:.3f}",
                    f"{compared_metrics[name]['b']:.3f}",
                    Text(f"{delta:+.3f}", style=style),
                )
            cli_render.console(plain=settings.plain).print(table)
            if names:
                wins = sum(_metric_improved(name, compared_metrics[name]["delta"]) for name in names)
                losses = sum(
                    compared_metrics[name]["delta"] != 0
                    and not _metric_improved(name, compared_metrics[name]["delta"])
                    for name in names
                )
                cli_render.console(plain=settings.plain).print(
                    Text(
                        f"B improves {wins} metric(s), regresses {losses}, ties {len(names) - wins - losses}.",
                        style="dim",
                    )
                )
