"""Click command for executing configured recipes."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import click
from rich.table import Table

from deepwiki_bench import recipes
from deepwiki_bench.providers.live_transports import ProviderAuthError
from deepwiki_bench.workflow import RunContext, WorkflowRunError
from deepwiki_bench_cli import cli_render


def _recipe_summary(raw: Mapping[str, Any]) -> str:
    if "stages" in raw and isinstance(raw["stages"], list):
        return " -> ".join(str(stage) for stage in raw["stages"])
    if "command" in raw:
        suffix = f" (base {raw['base']})" if raw.get("base") else ""
        return f"{raw['command']}{suffix}"
    if "nodes" in raw and isinstance(raw["nodes"], list):
        labels = []
        for node in raw["nodes"]:
            if isinstance(node, Mapping):
                labels.append(str(node.get("id") or node.get("kind") or node.get("command")))
        return " -> ".join(labels)
    return "?"


def register_recipe_command(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    fmt: Callable[..., str],
    cfg: Callable[..., Any],
    path: Callable[..., Path | None],
    repo: Callable[..., Path],
    questions: Callable[..., Path | None],
    confirm_live: Callable[..., Any],
    compile_recipe: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
) -> None:
    """Attach the recipe workflow command to the main CLI."""

    @cli.command("run")
    @common_options
    @click.argument("recipe", required=False)
    @click.option("--list", "list_recipes", is_flag=True, help="List configured recipes.")
    @click.option("--plan", "plan_only", is_flag=True, help="Plan only; no network.")
    @click.option("--dry-run", is_flag=True, help="Alias for --plan.")
    @click.option("--set", "overrides", multiple=True, metavar="KEY=VALUE")
    @click.option("--out", "out_dir", type=click.Path(path_type=str), default=None)
    @click.option("--name", default=None)
    @click.option("--max-cost", type=float, default=None)
    @click.option("--allow-unpriced", is_flag=True)
    @click.pass_context
    def run_recipe(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        recipe: str | None,
        list_recipes: bool,
        plan_only: bool,
        dry_run: bool,
        overrides: tuple[str, ...],
        out_dir: str | None,
        name: str | None,
        max_cost: float | None,
        allow_unpriced: bool,
    ) -> None:
        """Execute a configured recipe as a child-run workflow."""
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        selected_format = fmt(settings, format_value, json_flag)

        if list_recipes:
            configured = cfg(settings.config, "recipes", {})
            if not isinstance(configured, Mapping):
                configured = {}
            if selected_format == "json":
                emit_json(
                    envelope(
                        "run",
                        "listed",
                        data={
                            recipe_name: _recipe_summary(value)
                            for recipe_name, value in configured.items()
                            if isinstance(value, Mapping)
                        },
                    )
                )
            else:
                table = Table(
                    box=cli_render.ASCII if settings.plain else cli_render.ROUNDED,
                    border_style="cyan",
                    header_style="bold cyan",
                )
                table.add_column("recipe")
                table.add_column("stages")
                for recipe_name, value in configured.items():
                    if isinstance(value, Mapping):
                        table.add_row(str(recipe_name), _recipe_summary(value))
                cli_render.console(plain=settings.plain).print(table)
            return

        if recipe is None:
            raise cli_error(
                "missing recipe name.",
                hint="Pass a recipe name or use `run --list`.",
                code="usage_error",
                exit_code=2,
            )

        try:
            compiled = compile_recipe(settings, recipe, overrides)
        except recipes.RecipeError as exc:
            message = str(exc).replace("invalid recipe override path:", "invalid --set path:")
            message = message.replace("invalid recipe override:", "invalid --set override:")
            hint = exc.hint
            if message.startswith("unknown recipe:"):
                hint = "Run `deepwiki-bench run --list` to see configured recipes."
            raise cli_error(message, hint=hint, code=exc.code, exit_code=exc.exit_code) from exc

        workflow = compiled.workflow
        selected_out = path(out_dir, Path.cwd()) or compiled.out_dir or settings.runs_dir
        context = RunContext(
            repo=compiled.repo or repo(settings),
            questions=compiled.questions or questions(settings, None),
            out_dir=selected_out,
        )
        try:
            plan = workflow.plan(context)
        except (ValueError, OSError) as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc

        if plan_only or dry_run:
            if selected_format == "json":
                emit_json(envelope("run", "planned", data=plan.model_dump(mode="json")))
            else:
                table = Table(
                    box=cli_render.ASCII if settings.plain else cli_render.ROUNDED,
                    border_style="cyan",
                    header_style="bold cyan",
                )
                for column in (
                    "node", "kind", "model", "reqs", "tokens", "est ($)", "upper ($)", "priced"
                ):
                    table.add_column(column)
                for node in plan.nodes:
                    table.add_row(
                        node.node_id,
                        node.kind,
                        node.model or "-",
                        str(node.requests),
                        f"{node.input_tokens:,}",
                        f"${node.estimated_cost_usd:.4f}" if node.price_available else "n/a",
                        f"${node.upper_cost_usd:.4f}" if node.price_available else "n/a",
                        "yes" if node.price_available else "no",
                    )
                cli_render.console(plain=settings.plain).print(table)
            return

        if plan.has_unpriced and not allow_unpriced:
            unpriced = [node.node_id for node in plan.nodes if not node.price_available]
            raise cli_error(
                "Unpriced node(s) cannot be checked against --max-cost:"
                f" {', '.join(unpriced)}.",
                hint="Add pricing to cost.py or pass --allow-unpriced.",
                code="cost_exceeded",
                exit_code=3,
            )

        ceiling = max_cost if max_cost is not None else float(cfg(settings.config, "cost.max_usd", 5.0))
        if plan.total_upper_usd > ceiling:
            raise cli_error(
                f"Workflow upper-bound cost ${plan.total_upper_usd:.4f} exceeds"
                f" --max-cost ${ceiling:.2f}.",
                hint="Raise --max-cost or reduce corpus/query scope.",
                code="cost_exceeded",
                exit_code=3,
            )

        confirm_live(settings, f"workflow '{recipe}'")
        try:
            result = workflow.run(context, plan=plan, name=name)
        except WorkflowRunError as exc:
            cause = exc.__cause__
            exit_code = 2 if isinstance(cause, ValueError) else 4
            code = "validation_error" if exit_code == 2 else "provider_error"
            raise cli_error(str(exc), code=code, exit_code=exit_code) from exc
        except ProviderAuthError as exc:
            raise cli_error(
                str(exc),
                hint="Set the provider key in the environment.",
                code="missing_api_key",
                exit_code=3,
            ) from exc
        except ValueError as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc
        except Exception as exc:
            raise cli_error(str(exc), code="provider_error", exit_code=4) from exc

        if selected_format == "json":
            emit_json(
                envelope(
                    "run",
                    result.status,
                    run_id=result.run_id,
                    data=result.model_dump(mode="json"),
                )
            )
            return

        table = Table(
            box=cli_render.ASCII if settings.plain else cli_render.ROUNDED,
            border_style="cyan",
            header_style="bold cyan",
        )
        for column in ("node", "kind", "status", "metrics", "cost ($)"):
            table.add_column(column)
        for node in result.node_runs:
            table.add_row(
                node.node_id,
                node.kind,
                node.status,
                str(len(node.metrics)),
                f"{node.usage.cost_usd:.4f}",
            )
        cli_render.console(plain=settings.plain).print(table)
        click.echo(f"workflow run: {result.run_dir}")
        click.echo(
            f"usage: {result.total_usage.requests} requests, "
            f"{result.total_usage.input_tokens:,} input tokens, "
            f"${result.total_usage.cost_usd:.4f}"
        )
