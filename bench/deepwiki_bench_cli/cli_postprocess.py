"""Click commands for reranking and generating from completed runs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
from rich.panel import Panel
from rich.text import Text

from deepwiki_bench import cost, runio
from deepwiki_bench.providers.live_transports import LiveGenerator, LiveReranker
from deepwiki_bench.runners.generate import GenerateRunner
from deepwiki_bench.runners.rerank import RerankRunner
from deepwiki_bench_cli import cli_render


def register_postprocess_commands(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    resolve_run_dir: Callable[..., Path],
    load_queries: Callable[..., Any],
    load_ranked: Callable[..., Any],
    cfg: Callable[..., Any],
    fmt: Callable[..., str],
    path: Callable[..., Path | None],
    baseline_path: Callable[..., Path | None],
    require_key: Callable[..., Any],
    confirm_live: Callable[..., Any],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach rerank and generate commands to the main CLI."""

    @cli.command()
    @common_options
    @click.argument("run")
    @click.option("--provider", type=click.Choice(["voyage"]), default="voyage")
    @click.option("--model", default="rerank-3")
    @click.option("--top-k", type=int, default=20)
    @click.option("--max-cost", type=float, default=None)
    @click.option("--dry-run", is_flag=True, help="Preflight only; no network.")
    @click.option("--out", "out_dir", type=click.Path(path_type=str), default=None)
    @click.option("--name", default=None)
    @click.option("--baseline", type=click.Path(path_type=str), default=None)
    @click.pass_context
    def rerank(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        run: str,
        provider: str,
        model: str,
        top_k: int,
        max_cost: float | None,
        dry_run: bool,
        out_dir: str | None,
        name: str | None,
        baseline: str | None,
    ) -> None:
        """Rerank a completed retrieval run."""
        settings = merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
        parent_dir = resolve_run_dir(settings, run)
        parent = runio.load_manifest(parent_dir)
        queries = load_queries(parent_dir)
        ranked = load_ranked(parent_dir)
        if not queries:
            raise cli_error("parent run has no queries.", code="validation_error", exit_code=2)
        candidate_texts = [
            result.chunk.text
            for query in queries
            for result in sorted(ranked.get(query.id, ()), key=lambda item: item.rank)[:top_k]
        ]
        tokens = sum(cost.estimate_tokens(text) for text in candidate_texts)
        quote = cost.quote("voyage", model, requests=len(queries), input_tokens=tokens)
        ceiling = max_cost if max_cost is not None else float(cfg(settings.config, "cost.max_usd", 5.0))
        if quote.upper_usd > ceiling:
            raise cli_error(
                f"Upper-bound cost ${quote.upper_usd:.4f} exceeds --max-cost ${ceiling:.2f}.",
                hint="Raise --max-cost or rerank fewer candidates.",
                code="cost_exceeded",
                exit_code=3,
            )

        selected_fmt = fmt(settings, format_value, json_flag)
        if selected_fmt != "json":
            cli_render.header(
                repository=str(parent.get("repo", {}).get("path", parent_dir)),
                revision=parent.get("repo", {}).get("revision"),
                files=int(parent.get("repo", {}).get("files", 0)),
                chunks=int(parent.get("chunking", {}).get("chunks", 0)),
                queries=len(queries),
                provider=provider,
                model=model,
                plain=settings.plain,
            )
            cli_render.cost_panel(
                provider=provider,
                model=model,
                files=int(parent.get("repo", {}).get("files", 0)),
                chunks=len(candidate_texts),
                queries=len(queries),
                requests=quote.requests,
                tokens=quote.input_tokens,
                cost=quote.cost_usd,
                upper=quote.upper_usd,
                max_cost=ceiling,
                plain=settings.plain,
            )

        if dry_run:
            if selected_fmt == "json":
                emit_json(
                    envelope(
                        "rerank",
                        "planned",
                        data={
                            "parent_run_id": parent.get("run_id"),
                            "queries": len(queries),
                            "candidates": len(candidate_texts),
                            "provider": provider,
                            "model": model,
                            "input_tokens": quote.input_tokens,
                            "estimated_cost_usd": quote.cost_usd,
                            "upper_cost_usd": quote.upper_usd,
                            "max_cost_usd": ceiling,
                        },
                    )
                )
            return

        require_key(provider)
        confirm_live(settings, "rerank")
        try:
            result = RerankRunner().run(
                parent_dir,
                out_dir=path(out_dir, Path.cwd()) or settings.runs_dir,
                model=model,
                top_k=top_k,
                name=name,
                reranker=LiveReranker(model=model),
                baseline=baseline_path(settings, baseline),
            )
        except Exception as exc:
            raise cli_error(str(exc), code="provider_error", exit_code=4) from exc

        if selected_fmt == "json":
            emit_json(
                envelope(
                    "rerank",
                    "succeeded",
                    run_id=result.child_dir.name,
                    data={
                        "parent_run_id": result.manifest.get("parent_run_id"),
                        "metrics": result.metrics,
                        "intervals": {key: list(value) for key, value in result.intervals.items()},
                        "baseline": result.manifest.get("baseline", {}),
                        "usage": result.manifest.get("usage", {}),
                        "artifacts": result.manifest.get("artifacts", []),
                        "run_dir": str(result.child_dir),
                    },
                )
            )
        else:
            cli_render.results(
                metrics=result.metrics,
                intervals=result.intervals,
                baseline={
                    key: float(value)
                    for key, value in result.manifest.get("baseline", {}).get("metrics", {}).items()
                    if isinstance(value, (int, float))
                },
                explain=False,
                plain=settings.plain,
            )
            cli_render.artifacts(
                result.child_dir,
                [str(item["name"]) for item in result.manifest.get("artifacts", [])] + ["manifest.json"],
                plain=settings.plain,
            )

    @cli.command()
    @common_options
    @click.argument("run")
    @click.option("--provider", type=click.Choice(["openai"]), default="openai")
    @click.option("--model", default="gpt-5.4-mini")
    @click.option("--modules", type=int, default=10)
    @click.option("--max-cost", type=float, default=None)
    @click.option("--dry-run", is_flag=True, help="Preflight only; no network.")
    @click.option("--out", "out_dir", type=click.Path(path_type=str), default=None)
    @click.option("--name", default=None)
    @click.option("--baseline", type=click.Path(path_type=str), default=None)
    @click.pass_context
    def generate(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        run: str,
        provider: str,
        model: str,
        modules: int,
        max_cost: float | None,
        dry_run: bool,
        out_dir: str | None,
        name: str | None,
        baseline: str | None,
    ) -> None:
        """Generate documentation and score citations from a completed run."""
        settings = merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
        parent_dir = resolve_run_dir(settings, run)
        parent = runio.load_manifest(parent_dir)
        queries = load_queries(parent_dir)
        ranked = load_ranked(parent_dir)
        selected = queries[:modules]
        if not selected:
            raise cli_error("parent run has no queries.", code="validation_error", exit_code=2)
        context_size = int(cfg(settings.config, "generation.context_top_k", 5))
        texts = []
        for query in selected:
            texts.append(query.text)
            texts.extend(
                result.chunk.text
                for result in sorted(ranked.get(query.id, ()), key=lambda item: item.rank)[:context_size]
            )
        tokens = sum(cost.estimate_tokens(text) for text in texts)
        try:
            quote = cost.quote(provider, model, requests=len(selected), input_tokens=tokens)
        except cost.UnknownModelError:
            quote = None
        ceiling = max_cost if max_cost is not None else float(cfg(settings.config, "cost.max_usd", 5.0))
        if quote is not None and quote.upper_usd > ceiling:
            raise cli_error(
                f"Upper-bound cost ${quote.upper_usd:.4f} exceeds --max-cost ${ceiling:.2f}.",
                hint="Raise --max-cost or generate fewer modules.",
                code="cost_exceeded",
                exit_code=3,
            )

        selected_fmt = fmt(settings, format_value, json_flag)
        if selected_fmt != "json":
            cli_render.header(
                repository=str(parent.get("repo", {}).get("path", parent_dir)),
                revision=parent.get("repo", {}).get("revision"),
                files=int(parent.get("repo", {}).get("files", 0)),
                chunks=int(parent.get("chunking", {}).get("chunks", 0)),
                queries=len(selected),
                provider=provider,
                model=model,
                plain=settings.plain,
            )
            if quote is not None:
                cli_render.cost_panel(
                    provider=provider,
                    model=model,
                    files=int(parent.get("repo", {}).get("files", 0)),
                    chunks=int(parent.get("chunking", {}).get("chunks", 0)),
                    queries=len(selected),
                    requests=quote.requests,
                    tokens=quote.input_tokens,
                    cost=quote.cost_usd,
                    upper=quote.upper_usd,
                    max_cost=ceiling,
                    plain=settings.plain,
                )
            else:
                cli_render.console(plain=settings.plain).print(
                    Panel(
                        Text(f"{len(selected)} modules · ~{tokens:,} input tokens\nprice unavailable for {model}"),
                        title="cost preflight",
                        border_style="yellow",
                    )
                )

        if dry_run:
            if selected_fmt == "json":
                emit_json(
                    envelope(
                        "generate",
                        "planned",
                        data={
                            "parent_run_id": parent.get("run_id"),
                            "modules": len(selected),
                            "provider": provider,
                            "model": model,
                            "input_tokens": tokens,
                            "estimated_cost_usd": quote.cost_usd if quote else None,
                            "upper_cost_usd": quote.upper_usd if quote else None,
                            "max_cost_usd": ceiling,
                        },
                    )
                )
            return

        require_key("openai")
        confirm_live(settings, "generate")
        try:
            result = GenerateRunner().run(
                parent_dir,
                out_dir=path(out_dir, Path.cwd()) or settings.runs_dir,
                generator=LiveGenerator(model=model),
                modules=modules,
                name=name,
                baseline=baseline_path(settings, baseline),
            )
        except Exception as exc:
            raise cli_error(str(exc), code="provider_error", exit_code=4) from exc

        if selected_fmt == "json":
            emit_json(
                envelope(
                    "generate",
                    "succeeded",
                    run_id=result.child_dir.name,
                    data={
                        "parent_run_id": result.manifest.get("parent_run_id"),
                        "metrics": result.metrics,
                        "intervals": {key: list(value) for key, value in result.manifest.get("intervals", {}).items()},
                        "baseline": result.manifest.get("baseline", {}),
                        "usage": result.manifest.get("usage", {}),
                        "artifacts": result.manifest.get("artifacts", []),
                        "run_dir": str(result.child_dir),
                    },
                )
            )
        else:
            cli_render.results(
                metrics=result.metrics,
                intervals={key: tuple(value) for key, value in result.manifest.get("intervals", {}).items()},
                baseline={
                    key: float(value)
                    for key, value in result.manifest.get("baseline", {}).get("metrics", {}).items()
                    if isinstance(value, (int, float))
                },
                explain=False,
                plain=settings.plain,
            )
            cli_render.artifacts(
                result.child_dir,
                [str(item["name"]) for item in result.manifest.get("artifacts", [])] + ["manifest.json"],
                plain=settings.plain,
            )
