"""Click command for linear benchmark runs (ADR 0005)."""

from __future__ import annotations

import json
import math
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
# pyrefly: ignore[missing-import]
from cerberus_bench import cost
# pyrefly: ignore[missing-import]
from cerberus_bench.pipeline import run_pipeline
# pyrefly: ignore[missing-import]
from cerberus_bench.providers.live_transports import (
    LiveDecisionProvider,
    LiveGenerator,
    LiveReranker,
    ProviderAuthError,
    build_embedding_provider,
)
# pyrefly: ignore[missing-import]
from cerberus_bench.report import StageReport, render_myst, write_report
# pyrefly: ignore[missing-import]
from cerberus_bench.run_config import RunConfig
# pyrefly: ignore[missing-import]
from cerberus_bench.runners.retrieval import RetrievalRunner

# pyrefly: ignore[missing-import]
from cerberus_bench_cli.summary import format_summary, summary_payload

_SUPPORTED_STAGES: tuple[str, ...] = ("retrieve", "rerank", "decider", "purity", "generate")
_PREFLIGHT_DIR = Path(tempfile.gettempdir()) / "cerberus-bench-preflight"


def _strings(value: Any, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    return default


def _parse_stages(raw: str) -> tuple[str, ...]:
    stages = tuple(part.strip() for part in raw.split(",") if part.strip())
    if not stages:
        raise ValueError("--stages must name at least one stage")
    unsupported = next(
        (stage for stage in stages if stage not in _SUPPORTED_STAGES), None
    )
    if unsupported is not None:
        raise ValueError(
            f"unsupported stage {unsupported!r}; only {', '.join(_SUPPORTED_STAGES)} is implemented"
        )
    return stages


def _parse_gates(gates: tuple[str, ...]) -> tuple[tuple[str, float], ...]:
    parsed: list[tuple[str, float]] = []
    for gate in gates:
        if "=" not in gate:
            raise ValueError(f"invalid --fail-under value: {gate}")
        name, raw = gate.split("=", 1)
        if not name:
            raise ValueError(f"invalid --fail-under metric: {gate}")
        try:
            threshold = float(raw)
        except ValueError as exc:
            raise ValueError(f"invalid --fail-under threshold: {gate}") from exc
        if not math.isfinite(threshold):
            raise ValueError(f"--fail-under threshold must be finite: {gate}")
        parsed.append((name, threshold))
    return tuple(parsed)


def _emit_summary(
    stages: tuple[StageReport, ...],
    *,
    as_json: bool,
    quiet: bool,
    report_path: str | None = None,
) -> None:
    if quiet:
        return
    if as_json:
        payload: dict[str, Any] = {"stages": summary_payload(stages)}
        if report_path:
            payload["report"] = report_path
        click.echo(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        )
        return
    text = format_summary(stages)
    if report_path:
        lines = text.splitlines()
        if lines:
            lines[-1] = f"{lines[-1]} | report {report_path}"
            text = "\n".join(lines)
    click.echo(text)


def _preflight(config: RunConfig) -> cost.Quote:
    prepared = RetrievalRunner().prepare(config.to_spec(_PREFLIGHT_DIR))
    return cost.quote_texts(
        config.provider,
        config.model,
        [chunk.text for chunk in prepared.chunks]
        + [query.text for query in prepared.queries],
    )


def register_run_command(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    path: Callable[..., Path | None],
    repo: Callable[..., Path],
    cfg: Callable[..., Any],
    provider_defaults: Callable[..., tuple[str, int | None]],
    questions_path: Callable[..., Path | None],
    require_key: Callable[..., Any],
    confirm_live: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach the linear ``run`` command to the main CLI."""

    @cli.command("run")
    @common_options
    @click.option("--repo", "repo_override", type=click.Path(path_type=str), help="Repository root.")
    @click.option("--questions", type=click.Path(exists=False, path_type=str), help="Query JSON file.")
    @click.option(
        "--stages",
        "stages_value",
        default="retrieve",
        show_default=True,
        metavar="LIST",
        help="Comma-separated stage list.",
    )
    @click.option("--provider", type=click.Choice(["openai", "voyage", "voyage-context"]), default=None)
    @click.option("--model", default=None, help="Embedding model.")
    @click.option("--dimensions", type=int, default=None, help="Embedding dimensions.")
    @click.option("--chunker", type=click.Choice(["cast", "word"]), default=None)
    @click.option("--budget", type=int, default=None, help="cAST budget in characters.")
    @click.option("--word-budget", type=int, default=None, help="Word chunk size.")
    @click.option("--word-overlap", type=int, default=None, help="Word chunk overlap.")
    @click.option("--top-k", type=int, default=None, help="Retrieved chunks per query.")
    @click.option("--k", "k_values", type=int, multiple=True, help="Recall cutoffs.")
    @click.option("--stride", type=int, default=None, help="Deterministic file stride.")
    @click.option("--max-files", type=int, default=None, help="Cap discovered source files.")
    @click.option("--max-cost", type=float, default=None, help="Upper-bound USD ceiling.")
    @click.option("--rerank-model", default=None, help="Reranker model.")
    @click.option("--rerank-top-n", type=int, default=None, help="Candidates to rerank.")
    @click.option("--decider-model", default=None, help="Perplexity Decider model.")
    @click.option(
        "--decider-mode",
        type=click.Choice(["pointwise", "packed"]),
        default=None,
        help="Score candidates one by one or in packed groups.",
    )
    @click.option("--decider-top-k", type=int, default=None, help="Candidates scored by the Decider.")
    @click.option("--decider-pack-size", type=int, default=None, help="Candidates per packed request.")
    @click.option("--context-file", type=click.Path(path_type=str), default=None,
                  help="JSON map of file/line to context prepended before embedding.")
    @click.option("--generate-model", default=None, help="Generation model.")
    @click.option("--generate-modules", type=int, default=None, help="Modules to generate.")
    @click.option(
        "--fail-under",
        "fail_under",
        multiple=True,
        metavar="METRIC=VALUE",
        help=(
            "Exit 1 when a metric is below the value. Use stage.metric when "
            "more than one stage exposes the same name."
        ),
    )
    @click.option("--dry-run", is_flag=True, help="Prepare retrieval and quote cost; no network.")
    @click.option("--output", type=click.Path(path_type=str), default=None, help="Write the MyST report to PATH.")
    @click.option("--quiet", "quiet_flag", is_flag=True, help="Suppress stdout; exit code only.")
    @click.pass_context
    def run(
        ctx: click.Context,
        json_flag: bool,
        format_value: str | None,
        plain_flag: bool,
        yes_flag: bool,
        no_input_flag: bool,
        repo_override: str | None,
        # pyrefly: ignore[internal-error]
        questions: str | None,
        stages_value: str,
        provider: str | None,
        model: str | None,
        dimensions: int | None,
        chunker: str | None,
        budget: int | None,
        word_budget: int | None,
        word_overlap: int | None,
        top_k: int | None,
        k_values: tuple[int, ...],
        stride: int | None,
        max_files: int | None,
        max_cost: float | None,
        rerank_model: str | None,
        rerank_top_n: int | None,
        decider_model: str | None,
        decider_mode: str | None,
        decider_top_k: int | None,
        decider_pack_size: int | None,
        context_file: str | None,
        generate_model: str | None,
        generate_modules: int | None,
        fail_under: tuple[str, ...],
        dry_run: bool,
        output: str | None,
        quiet_flag: bool,
    ) -> None:
        """Run a linear benchmark pipeline and print one summary line per stage."""
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        if dry_run and output is not None:
            raise cli_error(
                "--output cannot be used with --dry-run.",
                hint="Run without --dry-run to produce a report.",
                code="usage_error",
                exit_code=2,
            )

        selected_format = format_value or settings.format
        if selected_format in {"jsonl", "csv"}:
            raise cli_error(
                f"format {selected_format!r} is not supported by run.",
                hint="Use --json for a summary or --output for the MyST report.",
                code="usage_error",
                exit_code=2,
            )
        # pyrefly: ignore[internal-error]
        as_json = json_flag or settings.json_flag or selected_format == "json"
        # pyrefly: ignore[internal-error]
        quiet = quiet_flag or settings.quiet
        if output == "-" and (quiet or as_json):
            raise cli_error(
                "--output - cannot be combined with --quiet or --json.",
                hint="The report is the only stdout surface when --output - is used.",
                code="usage_error",
                exit_code=2,
            )
        try:
            parsed_gates = _parse_gates(fail_under)
        except ValueError as exc:
            raise cli_error(str(exc), code="usage_error", exit_code=2) from exc

        # pyrefly: ignore[internal-error]
        repository = path(repo_override, Path.cwd()) or repo(settings)
        selected_questions = questions_path(settings, questions)
        if selected_questions is None:
            raise cli_error(
                "no questions file supplied.",
                hint="Pass --questions or set queries.path in bench.toml.",
                code="usage_error",
                exit_code=2,
            )

        selected_provider = provider or str(
            cfg(settings.config, "embedding.provider", "voyage-context")
        )
        # pyrefly: ignore[internal-error]
        default_model, default_dims = provider_defaults(selected_provider)
        selected_model = model or str(
            cfg(settings.config, "embedding.model", default_model)
        )
        raw_dims = (
            # pyrefly: ignore[internal-error]
            dimensions
            if dimensions is not None  # pyrefly: ignore[internal-error]
            else cfg(settings.config, "embedding.dimensions", default_dims)  # pyrefly: ignore[internal-error]
        )
        selected_dims = int(raw_dims) if raw_dims is not None else None
        selected_chunker = chunker or str(
            cfg(settings.config, "chunking.strategy", "cast")
        )
        selected_budget = (
            budget
            if budget is not None
            else int(cfg(settings.config, "chunking.budget", 1400))
        )
        selected_word_budget = (
            word_budget
            if word_budget is not None
            else int(cfg(settings.config, "chunking.word_budget", 350))
        )
        selected_overlap = (
            word_overlap
            if word_overlap is not None
            else int(cfg(settings.config, "chunking.word_overlap", 100))
        )
        selected_top_k = (
            top_k
            if top_k is not None
            else int(cfg(settings.config, "retrieval.top_k", 10))
        )
        selected_k = k_values or tuple(cfg(settings.config, "queries.k", (1, 5, 10)))
        selected_stride = (
            stride
            if stride is not None
            else int(
                cfg(
                    settings.config,
                    "corpus.stride",
                    cfg(settings.config, "bench.stride", 1),
                )
            )
        )
        raw_max_files = (
            # pyrefly: ignore[internal-error]
            max_files
            if max_files is not None  # pyrefly: ignore[internal-error]
            else cfg(settings.config, "corpus.max_files")  # pyrefly: ignore[internal-error]
        )
        selected_max_files = int(raw_max_files) if raw_max_files is not None else None
        selected_max_cost = (
            max_cost
            if max_cost is not None
            else float(cfg(settings.config, "cost.max_usd", 5.0))
        )
        selected_rerank_model = rerank_model or str(
            cfg(settings.config, "rerank.model", "rerank-3")
        )
        raw_rerank_top_n = (
            # pyrefly: ignore[internal-error]
            rerank_top_n
            if rerank_top_n is not None  # pyrefly: ignore[internal-error]
            else cfg(settings.config, "rerank.top_n", 20)  # pyrefly: ignore[internal-error]
        )
        selected_rerank_top_n = int(raw_rerank_top_n)
        selected_decider_model = decider_model or str(
            cfg(settings.config, "decider.model", "pplx-decider-v1.3")
        )
        selected_decider_mode = decider_mode or str(
            cfg(settings.config, "decider.mode", "pointwise")
        )
        raw_decider_top_k = (
            # pyrefly: ignore[internal-error]
            decider_top_k
            if decider_top_k is not None  # pyrefly: ignore[internal-error]
            else cfg(settings.config, "decider.top_k", 100)  # pyrefly: ignore[internal-error]
        )
        selected_decider_top_k = int(raw_decider_top_k)
        raw_decider_pack = (
            # pyrefly: ignore[internal-error]
            decider_pack_size
            if decider_pack_size is not None  # pyrefly: ignore[internal-error]
            else cfg(settings.config, "decider.pack_size", 25)  # pyrefly: ignore[internal-error]
        )
        selected_decider_pack = int(raw_decider_pack)
        selected_generate_model = generate_model or str(
            cfg(settings.config, "generation.model", "gpt-5.4-mini")
        )
        raw_generate_modules = (
            # pyrefly: ignore[internal-error]
            generate_modules
            if generate_modules is not None  # pyrefly: ignore[internal-error]
            else cfg(settings.config, "generation.modules", 10)  # pyrefly: ignore[internal-error]
        )
        selected_generate_modules = int(raw_generate_modules)

        try:
            stages = _parse_stages(stages_value)
            config = RunConfig(
                repository=repository,
                questions=selected_questions,
                stages=stages,
                provider=selected_provider,
                model=selected_model,
                dimensions=selected_dims,
                chunker=selected_chunker,
                budget=selected_budget,
                word_budget=selected_word_budget,
                word_overlap=selected_overlap,
                top_k=selected_top_k,
                k_values=selected_k,
                stride=selected_stride,
                max_files=selected_max_files,
                extensions=_strings(
                    cfg(settings.config, "corpus.extensions", [".rs"]), (".rs",)
                ),
                exclude=_strings(cfg(settings.config, "corpus.exclude", []), ()),
                max_cost=selected_max_cost,
                context_file=Path(context_file) if context_file else None,
                rerank_model=selected_rerank_model,
                rerank_top_n=selected_rerank_top_n,
                decider_model=selected_decider_model,
                decider_mode=selected_decider_mode,
                decider_top_k=selected_decider_top_k,
                decider_pack_size=selected_decider_pack,
                generate_model=selected_generate_model,
                generate_modules=selected_generate_modules,
            )
        except ValueError as exc:
            raise cli_error(str(exc), code="usage_error", exit_code=2) from exc

        try:
            quote = _preflight(config)
        except (ValueError, OSError) as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc
        except cost.UnknownModelError as exc:
            raise cli_error(str(exc), code="config_error", exit_code=3) from exc
        if quote.upper_usd > config.max_cost:
            raise cli_error(
                f"Upper-bound cost ${quote.upper_usd:.4f} exceeds --max-cost ${config.max_cost:.2f}.",
                hint="Raise --max-cost or reduce the corpus/query count.",
                code="cost_exceeded",
                exit_code=3,
            )

        if dry_run:
            _emit_summary(
                (StageReport(name="dry-run", metrics={}),), as_json=as_json, quiet=quiet
            )
            return

        require_key(selected_provider)
        if "rerank" in config.stages:
            require_key("voyage")
        if "decider" in config.stages:
            require_key("perplexity")
        if "generate" in config.stages:
            require_key("openai")
        confirm_live(settings, "live run")
        reranker = (
            LiveReranker(model=config.rerank_model)
            if "rerank" in config.stages
            else None
        )
        decision_provider = (
            LiveDecisionProvider(provider="perplexity", model=config.decider_model)
            if "decider" in config.stages
            else None
        )
        generator = (
            LiveGenerator(model=config.generate_model)
            if "generate" in config.stages
            else None
        )

        try:
            provider_client = build_embedding_provider(
                selected_provider, selected_model, dimensions=selected_dims
            )
            with tempfile.TemporaryDirectory(prefix="cerberus-bench-") as workspace:
                result = run_pipeline(
                    config,
                    workspace=Path(workspace),
                    provider=provider_client,
                    reranker=reranker,
                    generator=generator,
                    decider=decision_provider,
                )
        except ProviderAuthError as exc:
            raise cli_error(str(exc), code="missing_api_key", exit_code=3) from exc
        except ValueError as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc
        except Exception as exc:
            raise cli_error(str(exc), code="provider_error", exit_code=4) from exc

        stage_metrics = {stage.name: stage.metrics for stage in result.stages}
        for name, threshold in parsed_gates:
            if "." in name:
                stage_name, metric_name = name.split(".", 1)
                if (
                    stage_name not in stage_metrics
                    or metric_name not in stage_metrics[stage_name]
                ):
                    raise cli_error(
                        f"unknown metric in --fail-under: {name}",
                        code="usage_error",
                        exit_code=2,
                    )
                value = stage_metrics[stage_name][metric_name]
            else:
                matches = [
                    (stage.name, stage.metrics[name])
                    for stage in result.stages
                    if name in stage.metrics
                ]
                if not matches:
                    raise cli_error(
                        f"unknown metric in --fail-under: {name}",
                        code="usage_error",
                        exit_code=2,
                    )
                if len(matches) > 1:
                    raise cli_error(
                        f"ambiguous metric in --fail-under: {name}",
                        hint=(
                            "Use one of: "
                            + ", ".join(f"{stage}.{name}" for stage, _ in matches)
                        ),
                        code="usage_error",
                        exit_code=2,
                    )
                value = matches[0][1]
            if not math.isfinite(value):
                raise cli_error(
                    f"metric {name} is not finite",
                    code="usage_error",
                    exit_code=2,
                )
            if value < threshold:
                raise cli_error(
                    f"gate failed: {name}={value:.4f} < {threshold:.4f}",
                    code="gate_failed",
                    exit_code=1,
                )

        if output is not None:
            report_text = render_myst(result.report)
            if output == "-":
                click.echo(report_text)
                return
            target = Path(output).expanduser()
            try:
                write_report(target, report_text)
            except OSError as exc:
                raise cli_error(
                    f"cannot write report: {exc}",
                    code="output_error",
                    exit_code=2,
                ) from exc
            _emit_summary(
                result.stages,
                as_json=as_json,
                quiet=quiet,
                report_path=str(target),
            )
            return

        _emit_summary(result.stages, as_json=as_json, quiet=quiet)
