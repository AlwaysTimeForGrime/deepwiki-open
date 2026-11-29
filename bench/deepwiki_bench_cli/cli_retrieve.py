"""Click command for retrieval runs."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

from deepwiki_bench import cost
from deepwiki_bench.config import RunSpec
from deepwiki_bench.logging_setup import add_run_log, remove_run_log
from deepwiki_bench.providers.live_transports import ProviderAuthError, build_embedding_provider
from deepwiki_bench.runners.retrieval import RetrievalRunner
from deepwiki_bench_cli import cli_render


def register_retrieve_command(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    fmt: Callable[..., str],
    path: Callable[..., Path | None],
    repo: Callable[..., Path],
    cfg: Callable[..., Any],
    provider_defaults: Callable[..., tuple[str, int | None]],
    questions_path: Callable[..., Path | None],
    baseline_path: Callable[..., Path | None],
    require_key: Callable[..., Any],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
    check_fail_under: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach the retrieval command to the main CLI."""

    @cli.command()
    @common_options
    @click.option("--repo", "repo_override", type=click.Path(path_type=str), help="Repository root.")
    @click.option("--questions", type=click.Path(exists=False, path_type=str), help="Query JSON file.")
    @click.option("--chunker", type=click.Choice(["cast", "word"]), default=None)
    @click.option("--budget", type=int, default=None, help="cAST budget in characters.")
    @click.option("--word-budget", type=int, default=None, help="Word chunk size.")
    @click.option("--word-overlap", type=int, default=None, help="Word chunk overlap.")
    @click.option("--provider", type=click.Choice(["openai", "voyage", "voyage-context"]), default=None)
    @click.option("--model", default=None, help="Embedding model.")
    @click.option("--dimensions", type=int, default=None, help="Embedding dimensions.")
    @click.option("--top-k", type=int, default=None, help="Retrieved chunks per query.")
    @click.option("--k", "k_values", type=int, multiple=True, help="Recall cutoffs.")
    @click.option("--stride", type=int, default=None, help="Deterministic file stride.")
    @click.option("--max-files", type=int, default=None, help="Cap discovered source files.")
    @click.option("--max-cost", type=float, default=None, help="Upper-bound USD ceiling.")
    @click.option("--dry-run", is_flag=True, help="Preflight only; no network.")
    @click.option("--out", "out_dir", type=click.Path(path_type=str), default=None)
    @click.option("--name", default=None, help="Run name suffix.")
    @click.option("--baseline", type=click.Path(path_type=str), default=None)
    @click.option("--fail-under", "fail_under", multiple=True, metavar="METRIC=VALUE")
    @click.option("--no-report", is_flag=True, help="Skip report.html.")
    @click.option("--explain", is_flag=True, help="Explain metric definitions.")
    @click.pass_context
    def retrieve(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        repo_override: str | None,
        questions: str | None,
        chunker: str | None,
        budget: int | None,
        word_budget: int | None,
        word_overlap: int | None,
        provider: str | None,
        model: str | None,
        dimensions: int | None,
        top_k: int | None,
        k_values: tuple[int, ...],
        stride: int | None,
        max_files: int | None,
        max_cost: float | None,
        dry_run: bool,
        out_dir: str | None,
        name: str | None,
        baseline: str | None,
        fail_under: tuple[str, ...],
        no_report: bool,
        explain: bool,
    ) -> None:
        """Embed, retrieve, and score a repository."""
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        output_format = fmt(settings, format_value, json_flag)
        repository = path(repo_override, Path.cwd()) or repo(settings)
        selected_provider = provider or str(cfg(settings.config, "embedding.provider", "voyage-context"))
        default_model, default_dims = provider_defaults(selected_provider)
        selected_model = model or str(cfg(settings.config, "embedding.model", default_model))
        selected_dims = dimensions if dimensions is not None else cfg(settings.config, "embedding.dimensions", default_dims)
        selected_questions = questions_path(settings, questions)
        if selected_questions is None:
            raise cli_error(
                "no questions file supplied.",
                hint="Pass --questions or set queries.path in bench.toml.",
                code="usage_error",
                exit_code=2,
            )
        selected_chunker = chunker or str(cfg(settings.config, "chunking.strategy", "cast"))
        selected_budget = budget if budget is not None else int(cfg(settings.config, "chunking.budget", 1400))
        selected_word_budget = word_budget if word_budget is not None else int(cfg(settings.config, "chunking.word_budget", 350))
        selected_overlap = word_overlap if word_overlap is not None else int(cfg(settings.config, "chunking.word_overlap", 100))
        selected_top_k = top_k if top_k is not None else int(cfg(settings.config, "retrieval.top_k", 10))
        selected_k = k_values or tuple(cfg(settings.config, "queries.k", (1, 5, 10)))
        selected_stride = (
            stride
            if stride is not None
            else int(cfg(settings.config, "corpus.stride", cfg(settings.config, "bench.stride", 1)))
        )
        selected_max_files = max_files if max_files is not None else cfg(settings.config, "corpus.max_files")
        selected_max_cost = max_cost if max_cost is not None else float(cfg(settings.config, "cost.max_usd", 5.0))
        selected_out = path(out_dir, Path.cwd()) or settings.runs_dir

        spec = RunSpec(
            repository=repository,
            evaluator="retrieval",
            questions=selected_questions,
            provider=selected_provider,
            model=selected_model,
            chunker=selected_chunker,
            budget=selected_budget,
            word_budget=selected_word_budget,
            word_overlap=selected_overlap,
            top_k=selected_top_k,
            k_values=selected_k,
            stride=selected_stride,
            out_dir=selected_out,
            name=name,
            max_cost=selected_max_cost,
            report=(not no_report) and bool(cfg(settings.config, "output.report", True)),
            baseline=baseline_path(settings, baseline),
            parameters={
                "dimensions": selected_dims,
                "extensions": cfg(settings.config, "corpus.extensions", [".rs"]),
                "exclude": cfg(settings.config, "corpus.exclude", []),
                "max_files": int(selected_max_files) if selected_max_files is not None else None,
            },
        )

        runner = RetrievalRunner()
        try:
            prepared = runner.prepare(spec)
        except (ValueError, OSError) as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc

        try:
            quote = cost.quote_texts(
                selected_provider,
                selected_model,
                [chunk.text for chunk in prepared.chunks] + [query.text for query in prepared.queries],
            )
        except cost.UnknownModelError as exc:
            raise cli_error(str(exc), code="config_error", exit_code=3) from exc

        if quote.upper_usd > selected_max_cost:
            raise cli_error(
                f"Upper-bound cost ${quote.upper_usd:.4f} exceeds --max-cost ${selected_max_cost:.2f}.",
                hint="Raise --max-cost or reduce the corpus/query count.",
                code="cost_exceeded",
                exit_code=3,
            )

        if output_format != "json":
            cli_render.header(
                repository=str(repository), revision=None, files=len(prepared.files), chunks=len(prepared.chunks),
                queries=len(prepared.queries), provider=selected_provider, model=selected_model, plain=settings.plain,
            )
            cli_render.cost_panel(
                provider=selected_provider, model=selected_model, files=len(prepared.files),
                chunks=len(prepared.chunks), queries=len(prepared.queries), requests=quote.requests,
                tokens=quote.input_tokens, cost=quote.cost_usd, upper=quote.upper_usd,
                max_cost=selected_max_cost, plain=settings.plain,
            )

        if dry_run:
            if output_format == "json":
                emit_json(
                    envelope(
                        "retrieve", "planned",
                        data={
                            "repo": str(repository), "files": len(prepared.files), "chunks": len(prepared.chunks),
                            "queries": len(prepared.queries), "provider": selected_provider, "model": selected_model,
                            "requests": quote.requests, "input_tokens": quote.input_tokens,
                            "estimated_cost_usd": quote.cost_usd, "upper_cost_usd": quote.upper_usd,
                            "max_cost_usd": selected_max_cost,
                        },
                    )
                )
            return

        require_key(selected_provider)
        if not settings.yes:
            if settings.no_input or not sys.stdin.isatty():
                raise cli_error(
                    "live run requires confirmation.",
                    hint="Pass --yes to run non-interactively.",
                    code="consent_required",
                    exit_code=3,
                )
            if not click.confirm("Continue?", default=False, err=True):
                raise cli_error("cancelled.", code="cancelled", exit_code=3)

        provider_client = build_embedding_provider(selected_provider, selected_model, dimensions=selected_dims)
        progress_cm = None
        progress_callback: Callable[[str, int, int], None] | None = None
        if output_format == "table" and not settings.quiet and not settings.plain and sys.stderr.isatty():
            from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn

            progress_cm = Progress(
                SpinnerColumn(), TextColumn("{task.description}"), BarColumn(), TextColumn("{task.completed}/{task.total}"),
                console=cli_render.error_console(plain=False), transient=True,
            )
            progress_cm.start()
            task_id = progress_cm.add_task("preparing", total=None)
            state: dict[str, str | None] = {"phase": None}

            def update_progress(phase: str, done: int, total: int) -> None:
                if phase != state["phase"]:
                    state["phase"] = phase
                    progress_cm.update(task_id, description=phase, completed=0, total=total)
                progress_cm.update(task_id, completed=done, total=total)

            progress_callback = update_progress

        run_log_handler: int | None = None

        def _on_run_dir(run_path: Path) -> None:
            nonlocal run_log_handler
            run_log_handler = add_run_log(run_path / "run.log")

        try:
            result = runner.run(
                spec, provider_client, prepared=prepared, progress=progress_callback, on_run_dir=_on_run_dir,
            )
        except ProviderAuthError as exc:
            raise cli_error(str(exc), code="missing_api_key", exit_code=3) from exc
        except Exception as exc:
            raise cli_error(str(exc), code="provider_error", exit_code=4) from exc
        finally:
            if progress_cm is not None:
                progress_cm.stop()
            if run_log_handler is not None:
                remove_run_log(run_log_handler)

        check_fail_under(fail_under, result.metrics)
        if output_format == "json":
            emit_json(
                envelope(
                    "retrieve", "succeeded", run_id=result.run_dir.name,
                    data={
                        "repo": result.manifest["repo"], "queries": result.manifest["queries"],
                        "chunking": result.manifest["chunking"], "provider": result.manifest["provider"],
                        "usage": result.manifest["usage"], "metrics": result.metrics,
                        "intervals": {metric: list(value) for metric, value in result.intervals.items()},
                        "baseline": result.manifest.get("baseline", {}), "artifacts": result.manifest["artifacts"],
                        "run_dir": str(result.run_dir),
                    },
                )
            )
        else:
            cli_render.results(
                metrics=result.metrics, intervals=result.intervals, baseline=result.baseline_metrics,
                explain=explain, plain=settings.plain,
            )
            cli_render.artifacts(
                result.run_dir,
                [str(item["name"]) for item in result.manifest["artifacts"]] + ["manifest.json", "run.log"],
                plain=settings.plain,
            )
