"""Click command tree for the DeepWiki evaluation bench."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import click
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from . import cli_render, cost, runio
from .chunking import build_chunker
from .config import RunSpec
from .corpus import build_corpus, discover_files
from .inspection import inspect_chunk, inspect_query, source_excerpt
from .logging_setup import add_run_log, remove_run_log, setup_logging
from .models import Query, RankedResult
from .providers.live_transports import (
    LiveGenerator,
    LiveReranker,
    ProviderAuthError,
    build_embedding_provider,
)
from .queries import QueryDataset
from .runners.generate import GenerateRunner
from .runners.purity import PurityRunner
from .runners.rerank import RerankRunner
from .runners.retrieval import RetrievalRunner
from .source import SourceLoader
from .workflow import (
    BenchWorkflow,
    DeciderNode,
    FunctionNode,
    GenerateNode,
    PurityNode,
    RerankNode,
    RetrieveNode,
    RunContext,
    WorkflowEdge,
    WorkflowRunError,
)

FORMATS = ("table", "json", "jsonl", "csv")

_RUST_KEYWORDS = {
    "as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum",
    "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod",
    "move", "mut", "pub", "ref", "return", "self", "static", "struct", "super", "trait",
    "true", "type", "unsafe", "use", "where", "while", "with", "yield",
}


# ---------------------------------------------------------------------------
# errors and settings


class CliError(click.ClickException):
    def __init__(
        self,
        message: str,
        *,
        hint: str | None = None,
        code: str = "usage_error",
        exit_code: int = 2,
    ) -> None:
        super().__init__(message)
        self.hint = hint
        self.code = code
        # Click declares a class default but reads this override from the instance.
        self.__dict__["exit_code"] = exit_code

    def show(self, file: Any = None) -> None:
        plain = "--plain" in sys.argv or "--no-color" in sys.argv
        console = cli_render.error_console(plain=plain)
        body = Text(str(self.message), style="" if plain else "bold red")
        if self.hint:
            _ = body.append("\n")
            _ = body.append(self.hint, style=None if plain else "dim")
        console.print(
            Panel(
                body,
                title="error",
                border_style="none" if plain else "red",
                box=cli_render.ASCII if plain else cli_render.ROUNDED,
            )
        )


@dataclass(frozen=True)
class Settings:
    config_path: Path
    config: dict[str, Any]
    profile: str
    repo: Path | None
    runs_dir: Path
    format: str | None
    json_flag: bool
    plain: bool
    color: str
    verbose: int
    quiet: bool
    log_file: Path | None
    log_json: bool
    yes: bool
    no_input: bool
    debug: bool


def _load_config(path: Path, *, required: bool) -> dict[str, Any]:
    if not path.exists():
        if required:
            raise CliError(f"config file not found: {path}", code="config_error")
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CliError(f"cannot read config: {exc}", code="config_error") from exc


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _cfg(config: dict[str, Any], dotted: str, default: Any = None) -> Any:
    node: Any = config
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def _path(value: Any, base: Path) -> Path | None:
    if value in (None, ""):
        return None
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else (base / path).resolve()


def _build_settings(
    *,
    config: str | None,
    profile: str | None,
    repo: str | None,
    runs_dir: str | None,
    format_: str | None,
    json_flag: bool,
    plain: bool,
    color: str,
    no_color: bool,
    verbose: int,
    quiet: bool,
    log_file: str | None,
    log_json: bool,
    yes: bool,
    no_input: bool,
    debug: bool,
    config_required: bool,
) -> Settings:
    config = config or os.environ.get("DEEPWIKI_BENCH_CONFIG")
    profile = profile or os.environ.get("DEEPWIKI_BENCH_PROFILE")
    repo = repo or os.environ.get("DEEPWIKI_BENCH_REPO")
    runs_dir = runs_dir or os.environ.get("DEEPWIKI_BENCH_RUNS_DIR")
    yes = yes or os.environ.get("DEEPWIKI_BENCH_YES", "").lower() in {"1", "true", "yes", "on"}
    no_color = no_color or bool(os.environ.get("NO_COLOR"))
    config_path = Path(config).expanduser() if config else Path("bench.toml")
    if config is None:
        config_path = Path("bench.toml")
    raw = _load_config(config_path, required=config_required)
    selected_profile = profile or str(_cfg(raw, "bench.profile", "default"))
    profile_data = _cfg(raw, f"profiles.{selected_profile}", {})
    if not isinstance(profile_data, dict):
        profile_data = {}
    merged = _deep_merge(raw, profile_data)
    base = config_path.parent.resolve() if config_path.parent != Path("") else Path.cwd()

    repo_value = repo or _cfg(merged, "bench.repo")
    runs_value = runs_dir or _cfg(merged, "bench.runs_dir", "runs")
    return Settings(
        config_path=config_path,
        config=merged,
        profile=selected_profile,
        repo=_path(repo_value, base),
        runs_dir=_path(runs_value, base) or (base / "runs"),
        format=format_,
        json_flag=json_flag,
        plain=plain,
        color="never" if no_color else color,
        verbose=verbose,
        quiet=quiet,
        log_file=_path(log_file, Path.cwd()) if log_file else None,
        log_json=log_json,
        yes=yes,
        no_input=no_input,
        debug=debug,
    )


def _fmt(settings: Settings, format_value: str | None = None, json_flag: bool = False) -> str:
    if format_value:
        selected = format_value
    elif json_flag or settings.json_flag:
        selected = "json"
    elif settings.format:
        selected = settings.format
    else:
        selected = "table" if sys.stdout.isatty() else "json"
    if selected in {"jsonl", "csv"}:
        raise CliError(
            f"format '{selected}' is not implemented for this command.",
            hint="Use --format table or --format json.",
            code="usage_error",
            exit_code=2,
        )
    return selected


def _repo(settings: Settings) -> Path:
    return settings.repo or Path.cwd()


def _questions(settings: Settings, override: str | None) -> Path | None:
    if override:
        return _path(override, Path.cwd())
    value = _cfg(settings.config, "queries.path")
    base = settings.config_path.parent.resolve()
    return _path(value, base)


def _baseline_path(settings: Settings, value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value)
    if path.exists():
        return path
    candidate = settings.runs_dir / value
    if candidate.exists():
        return candidate
    raise CliError(f"baseline not found: {value}", code="validation_error", exit_code=2)


def _suffixes(settings: Settings) -> tuple[str, ...]:
    raw = _cfg(settings.config, "corpus.extensions", [".rs"])
    values = (raw,) if isinstance(raw, str) else tuple(raw) if isinstance(raw, (list, tuple)) else ()
    suffixes = tuple(
        value if value.startswith(".") else f".{value}"
        for value in (str(item).strip().lower() for item in values)
        if value
    )
    return suffixes or (".rs",)


def _provider_defaults(provider: str) -> tuple[str, int | None]:
    return {
        "openai": ("text-embedding-3-small", 256),
        "voyage": ("voyage-code-4", 1024),
        "voyage-context": ("voyage-context-4", 1024),
    }[provider]


def _require_key(provider: str) -> None:
    key = {
        "openai": "OPENAI_API_KEY",
        "voyage": "VOYAGE_API_KEY",
        "voyage-context": "VOYAGE_API_KEY",
        "perplexity": "PERPLEXITY_API_KEY",
    }.get(provider, "OPENAI_API_KEY")
    if not os.environ.get(key):
        raise CliError(
            f"{key} is not set.",
            hint=f"Set {key} in the environment, or run deepwiki-bench doctor.",
            code="missing_api_key",
            exit_code=3,
        )


def _confirm_live(settings: Settings, label: str = "live run") -> None:
    if settings.yes:
        return
    if settings.no_input or not sys.stdin.isatty():
        raise CliError(
            f"{label} requires confirmation.",
            hint="Pass --yes to run non-interactively.",
            code="consent_required",
            exit_code=3,
        )
    if not click.confirm("Continue?", default=False, err=True):
        raise CliError("cancelled.", code="cancelled", exit_code=3)


def _envelope(command: str, status: str, *, data: Any = None, run_id: str | None = None) -> dict[str, Any]:
    return {"schema_version": 1, "command": command, "run_id": run_id, "status": status, "data": data}


def _emit_json(payload: dict[str, Any]) -> None:
    click.echo(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False))


# ---------------------------------------------------------------------------
# shared command options


def common_options(func):
    func = click.option("--json", "json_flag", is_flag=True, help="Emit JSON on stdout.")(func)
    func = click.option("--format", "format_value", type=click.Choice(FORMATS), help="Output format.")(func)
    func = click.option("--plain", "plain_flag", is_flag=True, help="Disable styling.")(func)
    func = click.option("--yes", "yes_flag", is_flag=True, help="Auto-confirm prompts.")(func)
    func = click.option("--no-input", "no_input_flag", is_flag=True, help="Never prompt.")(func)
    return func


def _merged(settings: Settings, **kwargs: Any) -> Settings:
    return replace(
        settings,
        plain=settings.plain or kwargs.get("plain_flag", False),
        yes=settings.yes or kwargs.get("yes_flag", False),
        no_input=settings.no_input or kwargs.get("no_input_flag", False),
    )


# ---------------------------------------------------------------------------
# root


class BenchGroup(click.Group):
    """Group commands by what the user is trying to do."""

    sections = {
        "Start here": ("init", "doctor", "config"),
        "Prepare": ("scan", "chunks", "questions"),
        "Evaluate": ("run", "retrieve", "rerank", "purity", "generate"),
        "Explore": ("compare", "inspect", "runs", "report"),
        "Utility": ("completion",),
    }

    def format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        commands = {name: self.get_command(ctx, name) for name in self.list_commands(ctx)}
        seen: set[str] = set()
        with formatter.section("Commands"):
            for section, names in self.sections.items():
                rows = []
                for name in names:
                    command = commands.get(name)
                    if command is None:
                        continue
                    seen.add(name)
                    rows.append((name, command.get_short_help_str(limit=70)))
                if rows:
                    formatter.write_heading(section)
                    formatter.write_dl(rows)
            remaining = [
                (name, command.get_short_help_str(limit=70))
                for name, command in commands.items()
                if name not in seen and command is not None
            ]
            if remaining:
                formatter.write_heading("Other")
                formatter.write_dl(remaining)


@click.group(
    cls=BenchGroup,
    context_settings={"help_option_names": ["-h", "--help"], "max_content_width": 110},
    invoke_without_command=True,
)
@click.option("--config", type=click.Path(dir_okay=False, path_type=str), help="TOML config path.")
@click.option("--profile", default=None, help="Config profile.")
@click.option("--repo", type=click.Path(exists=False, path_type=str), help="Repository root.")
@click.option("--runs-dir", type=click.Path(path_type=str), help="Run artifacts root.")
@click.option("--format", "format_value", type=click.Choice(FORMATS), help="Output format.")
@click.option("--json", "json_flag", is_flag=True, help="Emit JSON on stdout.")
@click.option("--plain", is_flag=True, help="Disable styling.")
@click.option("--color", type=click.Choice(["auto", "always", "never"]), default="auto")
@click.option("--no-color", is_flag=True, help="Disable color.")
@click.option("-v", "--verbose", count=True, help="Increase diagnostic logging.")
@click.option("-q", "--quiet", is_flag=True, help="Errors only.")
@click.option("--log-file", type=click.Path(path_type=str), help="Additional log sink.")
@click.option("--log-json", is_flag=True, help="JSON diagnostic logs.")
@click.option("--yes", is_flag=True, help="Auto-confirm prompts.")
@click.option("--no-input", is_flag=True, help="Never prompt.")
@click.option("--debug", is_flag=True, help="Show tracebacks.")
@click.version_option(package_name="deepwiki-bench", prog_name="deepwiki-bench")
@click.pass_context
def cli(
    ctx: click.Context,
    config: str | None,
    profile: str | None,
    repo: str | None,
    runs_dir: str | None,
    format_value: str | None,
    json_flag: bool,
    plain: bool,
    color: str,
    no_color: bool,
    verbose: int,
    quiet: bool,
    log_file: str | None,
    log_json: bool,
    yes: bool,
    no_input: bool,
    debug: bool,
) -> None:
    """DeepWiki Bench - measure what retrieval actually finds."""
    try:
        settings = _build_settings(
            config=config,
            profile=profile,
            repo=repo,
            runs_dir=runs_dir,
            format_=format_value,
            json_flag=json_flag,
            plain=plain,
            color=color,
            no_color=no_color,
            verbose=verbose,
            quiet=quiet,
            log_file=log_file,
            log_json=log_json,
            yes=yes,
            no_input=no_input,
            debug=debug,
            config_required=False,
        )
    except CliError as exc:
        exc.show()
        raise click.exceptions.Exit(exc.exit_code) from exc

    setup_logging(
        verbosity=verbose,
        quiet=quiet,
        log_file=settings.log_file,
        log_json=log_json,
        debug=debug,
    )
    ctx.obj = settings
    if ctx.invoked_subcommand is None:
        cli_render.console(plain=settings.plain).print(cli_render.banner(plain=settings.plain))
        click.echo(ctx.get_help())


# ---------------------------------------------------------------------------
# retrieve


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
    settings = _merged(
        ctx.obj,
        plain_flag=plain_flag,
        yes_flag=yes_flag,
        no_input_flag=no_input_flag,
    )
    fmt = _fmt(settings, format_value, json_flag)
    repository = _path(repo_override, Path.cwd()) or _repo(settings)
    selected_provider = provider or str(_cfg(settings.config, "embedding.provider", "voyage-context"))
    default_model, default_dims = _provider_defaults(selected_provider)
    selected_model = model or str(_cfg(settings.config, "embedding.model", default_model))
    selected_dims = dimensions if dimensions is not None else _cfg(settings.config, "embedding.dimensions", default_dims)
    selected_questions = _questions(settings, questions)
    if selected_questions is None:
        raise CliError(
            "no questions file supplied.",
            hint="Pass --questions or set queries.path in bench.toml.",
            code="usage_error",
            exit_code=2,
        )
    selected_chunker = chunker or str(_cfg(settings.config, "chunking.strategy", "cast"))
    selected_budget = budget if budget is not None else int(_cfg(settings.config, "chunking.budget", 1400))
    selected_word_budget = word_budget if word_budget is not None else int(_cfg(settings.config, "chunking.word_budget", 350))
    selected_overlap = word_overlap if word_overlap is not None else int(_cfg(settings.config, "chunking.word_overlap", 100))
    selected_top_k = top_k if top_k is not None else int(_cfg(settings.config, "retrieval.top_k", 10))
    selected_k = k_values or tuple(_cfg(settings.config, "queries.k", (1, 5, 10)))
    selected_stride = (
        stride
        if stride is not None
        else int(_cfg(settings.config, "corpus.stride", _cfg(settings.config, "bench.stride", 1)))
    )
    selected_max_files = (
        max_files
        if max_files is not None
        else _cfg(settings.config, "corpus.max_files")
    )
    selected_max_cost = max_cost if max_cost is not None else float(_cfg(settings.config, "cost.max_usd", 5.0))
    selected_out = _path(out_dir, Path.cwd()) or settings.runs_dir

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
        report=(not no_report) and bool(_cfg(settings.config, "output.report", True)),
        baseline=_baseline_path(settings, baseline),
        parameters={
            "dimensions": selected_dims,
            "extensions": _cfg(settings.config, "corpus.extensions", [".rs"]),
            "exclude": _cfg(settings.config, "corpus.exclude", []),
            "max_files": (
                int(selected_max_files)
                if selected_max_files is not None
                else None
            ),
        },
    )

    runner = RetrievalRunner()
    try:
        prepared = runner.prepare(spec)
    except (ValueError, OSError) as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc

    try:
        quote = cost.quote_texts(
            selected_provider,
            selected_model,
            [chunk.text for chunk in prepared.chunks] + [query.text for query in prepared.queries],
        )
    except cost.UnknownModelError as exc:
        raise CliError(str(exc), code="config_error", exit_code=3) from exc

    if quote.upper_usd > selected_max_cost:
        raise CliError(
            f"Upper-bound cost ${quote.upper_usd:.4f} exceeds --max-cost ${selected_max_cost:.2f}.",
            hint="Raise --max-cost or reduce the corpus/query count.",
            code="cost_exceeded",
            exit_code=3,
        )

    if fmt != "json":
        cli_render.header(
            repository=str(repository),
            revision=None,
            files=len(prepared.files),
            chunks=len(prepared.chunks),
            queries=len(prepared.queries),
            provider=selected_provider,
            model=selected_model,
            plain=settings.plain,
        )
        cli_render.cost_panel(
            provider=selected_provider,
            model=selected_model,
            files=len(prepared.files),
            chunks=len(prepared.chunks),
            queries=len(prepared.queries),
            requests=quote.requests,
            tokens=quote.input_tokens,
            cost=quote.cost_usd,
            upper=quote.upper_usd,
            max_cost=selected_max_cost,
            plain=settings.plain,
        )

    if dry_run:
        if fmt == "json":
            _emit_json(
                _envelope(
                    "retrieve",
                    "planned",
                    data={
                        "repo": str(repository),
                        "files": len(prepared.files),
                        "chunks": len(prepared.chunks),
                        "queries": len(prepared.queries),
                        "provider": selected_provider,
                        "model": selected_model,
                        "requests": quote.requests,
                        "input_tokens": quote.input_tokens,
                        "estimated_cost_usd": quote.cost_usd,
                        "upper_cost_usd": quote.upper_usd,
                        "max_cost_usd": selected_max_cost,
                    },
                )
            )
        return

    _require_key(selected_provider)

    if not settings.yes:
        if settings.no_input or not sys.stdin.isatty():
            raise CliError(
                "live run requires confirmation.",
                hint="Pass --yes to run non-interactively.",
                code="consent_required",
                exit_code=3,
            )
        if not click.confirm("Continue?", default=False, err=True):
            raise CliError("cancelled.", code="cancelled", exit_code=3)

    provider_client = build_embedding_provider(
        selected_provider,
        selected_model,
        dimensions=selected_dims,
    )

    progress_cm = None
    progress_callback: Callable[[str, int, int], None] | None = None
    if fmt == "table" and not settings.quiet and not settings.plain and sys.stderr.isatty():
        from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn

        progress_cm = Progress(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            console=cli_render.error_console(plain=False),
            transient=True,
        )
        progress_cm.start()
        task = progress_cm.add_task("preparing", total=None)
        state: dict[str, str | None] = {"phase": None}

        def update_progress(phase: str, done: int, total: int) -> None:
            if phase != state["phase"]:
                state["phase"] = phase
                progress_cm.update(task, description=phase, completed=0, total=total)
            progress_cm.update(task, completed=done, total=total)

        progress_callback = update_progress

    run_log_handler: int | None = None

    def _on_run_dir(path: Path) -> None:
        nonlocal run_log_handler
        run_log_handler = add_run_log(path / "run.log")

    try:
        result = runner.run(
            spec,
            provider_client,
            prepared=prepared,
            progress=progress_callback,
            on_run_dir=_on_run_dir,
        )
    except ProviderAuthError as exc:
        raise CliError(str(exc), code="missing_api_key", exit_code=3) from exc
    except Exception as exc:
        raise CliError(str(exc), code="provider_error", exit_code=4) from exc
    finally:
        if progress_cm is not None:
            progress_cm.stop()
        if run_log_handler is not None:
            remove_run_log(run_log_handler)

    _check_fail_under(fail_under, result.metrics)

    if fmt == "json":
        _emit_json(
            _envelope(
                "retrieve",
                "succeeded",
                run_id=result.run_dir.name,
                data={
                    "repo": result.manifest["repo"],
                    "queries": result.manifest["queries"],
                    "chunking": result.manifest["chunking"],
                    "provider": result.manifest["provider"],
                    "usage": result.manifest["usage"],
                    "metrics": result.metrics,
                    "intervals": {name: list(value) for name, value in result.intervals.items()},
                    "baseline": result.manifest.get("baseline", {}),
                    "artifacts": result.manifest["artifacts"],
                    "run_dir": str(result.run_dir),
                },
            )
        )
    else:
        cli_render.results(
            metrics=result.metrics,
            intervals=result.intervals,
            baseline=result.baseline_metrics,
            explain=explain,
            plain=settings.plain,
        )
        cli_render.artifacts(
            result.run_dir,
            [str(item["name"]) for item in result.manifest["artifacts"]] + ["manifest.json", "run.log"],
            plain=settings.plain,
        )



def _metric_improved(name: str, delta: float) -> bool:
    lowered = name.lower()
    if lowered.startswith(("spill_rate", "unsupported_citations")):
        return delta < 0
    return delta > 0


def _check_fail_under(gates: tuple[str, ...], metrics: dict[str, float]) -> None:
    for gate in gates:
        if "=" not in gate:
            raise CliError(f"invalid --fail-under value: {gate}", code="usage_error", exit_code=2)
        name, raw = gate.split("=", 1)
        try:
            threshold = float(raw)
        except ValueError as exc:
            raise CliError(f"invalid --fail-under threshold: {gate}", code="usage_error", exit_code=2) from exc
        if name not in metrics:
            raise CliError(f"unknown metric in --fail-under: {name}", code="usage_error", exit_code=2)
        if metrics[name] < threshold:
            raise CliError(
                f"gate failed: {name}={metrics[name]:.4f} < {threshold:.4f}",
                code="gate_failed",
                exit_code=1,
            )


# ---------------------------------------------------------------------------
# recipes and the workflow kernel


@dataclass(frozen=True)
class CompiledRecipe:
    workflow: BenchWorkflow
    repo: Path | None = None
    questions: Path | None = None
    out_dir: Path | None = None


def _extract_context_overrides(
    raw: Mapping[str, Any], base_dir: Path
) -> dict[str, Path]:
    overrides: dict[str, Path] = {}
    params = raw.get("params")
    sources = [raw]
    if isinstance(params, Mapping):
        sources.append(params)
    for source in sources:
        for key in ("repo", "questions", "out_dir"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                resolved = _path(value, base_dir)
                if resolved is not None:
                    overrides[key] = resolved
    return overrides


def _parse_k_values(value: Any) -> list[int]:
    if isinstance(value, bool):
        raise ValueError("k values must be integers")
    if isinstance(value, int):
        return [value]
    if isinstance(value, str):
        return [int(part.strip()) for part in value.split(",") if part.strip()]
    return [int(item) for item in value]


def _node_from_command(
    settings: Settings,
    node_id: str,
    command: str,
    params: Mapping[str, Any],
) -> Any:
    normalized = command.strip().lower()
    node_cls_map = {
        "retrieve": RetrieveNode,
        "retrieval": RetrieveNode,
        "rerank": RerankNode,
        "purity": PurityNode,
        "generate": GenerateNode,
        "decider": DeciderNode,
        "function": FunctionNode,
    }
    cls = node_cls_map.get(normalized)
    if cls is None:
        raise CliError(
            f"unsupported recipe command/stage: {command}",
            code="config_error",
            exit_code=2,
        )

    raw_k = _cfg(settings.config, "queries.k", (1, 5, 10))
    configured_k = tuple(
        _parse_k_values(raw_k) if isinstance(raw_k, str) else raw_k
    )

    defaults: dict[str, Any] = {}
    if cls is RetrieveNode:
        raw_extensions = _cfg(settings.config, "corpus.extensions", [".rs"])
        raw_exclude = _cfg(settings.config, "corpus.exclude", [])
        defaults = {
            "provider": str(
                _cfg(settings.config, "embedding.provider", "voyage-context")
            ),
            "model": str(
                _cfg(settings.config, "embedding.model", "voyage-context-4")
            ),
            "dimensions": _cfg(settings.config, "embedding.dimensions", 1024),
            "chunker": str(_cfg(settings.config, "chunking.strategy", "cast")),
            "budget": int(_cfg(settings.config, "chunking.budget", 1400)),
            "word_budget": int(_cfg(settings.config, "chunking.word_budget", 350)),
            "word_overlap": int(
                _cfg(settings.config, "chunking.word_overlap", 100)
            ),
            "stride": int(
                _cfg(
                    settings.config,
                    "corpus.stride",
                    _cfg(settings.config, "bench.stride", 1),
                )
            ),
            "top_k": int(_cfg(settings.config, "retrieval.top_k", 10)),
            "max_files": (
                int(_cfg(settings.config, "corpus.max_files"))
                if _cfg(settings.config, "corpus.max_files") is not None
                else None
            ),
            "k_values": configured_k,
            "extensions": (
                (raw_extensions,)
                if isinstance(raw_extensions, str)
                else tuple(raw_extensions)
            ),
            "exclude": (
                (raw_exclude,)
                if isinstance(raw_exclude, str)
                else tuple(raw_exclude)
            ),
        }
    elif cls is RerankNode:
        defaults = {
            "model": str(_cfg(settings.config, "rerank.model", "rerank-3")),
            "top_k": int(_cfg(settings.config, "rerank.top_k", 20)),
        }
    elif cls is PurityNode:
        defaults = {
            "k_values": configured_k,
            "tokenizer": str(
                _cfg(settings.config, "purity.tokenizer", "tiktoken")
            ),
        }
    elif cls is GenerateNode:
        defaults = {
            "model": str(
                _cfg(settings.config, "generation.model", "gpt-5.4-mini")
            ),
            "modules": int(_cfg(settings.config, "generation.modules", 10)),
        }
    elif cls is DeciderNode:
        defaults = {
            "provider": str(
                _cfg(settings.config, "decider.provider", "perplexity")
            ),
            "model": str(
                _cfg(settings.config, "decider.model", "pplx-decider-v1.3")
            ),
            "mode": str(_cfg(settings.config, "decider.mode", "pointwise")),
            "top_k": int(_cfg(settings.config, "decider.top_k", 100)),
            "pack_size": int(_cfg(settings.config, "decider.pack_size", 25)),
            "k_values": configured_k,
        }
        min_score = _cfg(settings.config, "decider.min_score", None)
        if min_score is not None:
            defaults["min_score"] = float(min_score)
        base_url = _cfg(settings.config, "decider.base_url", None)
        if base_url:
            defaults["base_url"] = str(base_url)
        prompt_template = _cfg(settings.config, "decider.prompt_template", None)
        if prompt_template:
            defaults["prompt_template"] = str(prompt_template)

    mapped = dict(params)
    if "strategy" in mapped and "chunker" not in mapped:
        mapped["chunker"] = mapped.pop("strategy")
    if "k" in mapped and "k_values" not in mapped:
        mapped["k_values"] = _parse_k_values(mapped.pop("k"))
    if "threshold" in mapped and "min_score" not in mapped:
        mapped["min_score"] = mapped.pop("threshold")

    allowed = set(cls.model_fields) - {"id", "kind", "version"}
    filtered = {key: value for key, value in mapped.items() if key in allowed}
    merged = {**defaults, **filtered, "id": node_id}
    try:
        return cls.model_validate(merged)
    except ValueError as exc:
        raise CliError(
            f"invalid recipe node '{node_id}': {exc}",
            code="config_error",
            exit_code=2,
        ) from exc


def _apply_recipe_override(raw: dict[str, Any], item: str) -> None:
    if "=" not in item:
        raise CliError(
            f"invalid --set override: {item}", code="usage_error", exit_code=2
        )
    dotted, raw_value = item.split("=", 1)
    try:
        value: Any = json.loads(raw_value)
    except json.JSONDecodeError:
        value = raw_value

    parts = dotted.split(".")
    cursor: Any = raw
    for part in parts[:-1]:
        if isinstance(cursor, list):
            try:
                cursor = cursor[int(part)]
            except (ValueError, IndexError) as exc:
                raise CliError(
                    f"invalid --set path: {dotted}", code="usage_error", exit_code=2
                ) from exc
        elif isinstance(cursor, dict):
            cursor = cursor.setdefault(part, {})
        else:
            raise CliError(
                f"invalid --set path: {dotted}", code="usage_error", exit_code=2
            )
    last = parts[-1]
    if isinstance(cursor, list):
        try:
            cursor[int(last)] = value
        except (ValueError, IndexError) as exc:
            raise CliError(
                f"invalid --set path: {dotted}", code="usage_error", exit_code=2
            ) from exc
    elif isinstance(cursor, dict):
        cursor[last] = value
    else:
        raise CliError(
            f"invalid --set path: {dotted}", code="usage_error", exit_code=2
        )


def _compile_recipe(
    settings: Settings,
    recipe_name: str,
    overrides: tuple[str, ...] = (),
    *,
    _seen: frozenset[str] = frozenset(),
) -> CompiledRecipe:
    if recipe_name in _seen:
        raise CliError(
            f"cyclic recipe inheritance involving '{recipe_name}'",
            code="config_error",
            exit_code=2,
        )
    recipes = _cfg(settings.config, "recipes", {})
    if not isinstance(recipes, dict) or recipe_name not in recipes:
        raise CliError(
            f"unknown recipe: {recipe_name}",
            hint="Run `deepwiki-bench run --list` to see configured recipes.",
            code="config_error",
            exit_code=2,
        )
    recipe_value = recipes[recipe_name]
    if not isinstance(recipe_value, Mapping):
        raise CliError(
            f"invalid recipe '{recipe_name}': expected a table",
            code="config_error",
            exit_code=2,
        )
    raw = dict(recipe_value)
    for item in overrides:
        _apply_recipe_override(raw, item)

    config_parent = settings.config_path.parent
    base_dir = (
        config_parent.resolve() if config_parent != Path("") else Path.cwd()
    )
    context_overrides = _extract_context_overrides(raw, base_dir)
    raw_params = raw.get("params")
    shared_params: dict[str, Any] = dict(raw_params) if isinstance(raw_params, Mapping) else {}

    if "command" in raw:
        node = _node_from_command(
            settings, recipe_name, str(raw["command"]), shared_params
        )
        base_name = raw.get("base")
        if base_name:
            base = _compile_recipe(
                settings, str(base_name), (), _seen=_seen | {recipe_name}
            )
            merged_context = {
                "repo": context_overrides.get("repo", base.repo),
                "questions": context_overrides.get("questions", base.questions),
                "out_dir": context_overrides.get("out_dir", base.out_dir),
            }
            terminals = base.workflow.terminal_node_ids()
            if len(terminals) != 1:
                raise CliError(
                    f"recipe '{recipe_name}' cannot implicitly attach to base"
                    f" '{base_name}' with {len(terminals)} terminal nodes:"
                    f" {', '.join(terminals)}.",
                    hint="Define explicit 'nodes' and 'edges' instead of 'base'.",
                    code="config_error",
                    exit_code=2,
                )
            edges = list(base.workflow.effective_edges())
            edges.append(
                WorkflowEdge(src=terminals[0], dst=node.id, slot="parent")
            )
            try:
                workflow = BenchWorkflow(
                    name=recipe_name,
                    nodes=(*base.workflow.nodes, node),
                    edges=tuple(edges),
                )
            except ValueError as exc:
                raise CliError(
                    f"invalid recipe '{recipe_name}': {exc}",
                    code="config_error",
                    exit_code=2,
                ) from exc
            return CompiledRecipe(workflow=workflow, **merged_context)
        return CompiledRecipe(
            workflow=BenchWorkflow(name=recipe_name, nodes=(node,)),
            **context_overrides,
        )

    if "nodes" not in raw and "stages" in raw:
        stages = raw["stages"]
        if not isinstance(stages, list) or not stages:
            raise CliError(
                f"invalid recipe '{recipe_name}': stages must be a non-empty list",
                code="config_error",
                exit_code=2,
            )
        counts: dict[str, int] = {}
        for stage in stages:
            name = str(stage)
            counts[name] = counts.get(name, 0) + 1
        seen: dict[str, int] = {}
        nodes = []
        for stage in stages:
            name = str(stage)
            index = seen.get(name, 0)
            seen[name] = index + 1
            node_id = name if counts[name] == 1 else f"{name}-{index + 1}"
            nodes.append(
                _node_from_command(settings, node_id, name, shared_params)
            )
        return CompiledRecipe(
            workflow=BenchWorkflow(name=recipe_name, nodes=tuple(nodes)),
            **context_overrides,
        )

    if "nodes" in raw:
        raw_nodes = raw["nodes"]
        if not isinstance(raw_nodes, list) or not raw_nodes:
            raise CliError(
                f"invalid recipe '{recipe_name}': nodes must be a non-empty list",
                code="config_error",
                exit_code=2,
            )
        nodes = []
        for index, item in enumerate(raw_nodes):
            if not isinstance(item, Mapping):
                raise CliError(
                    f"invalid recipe '{recipe_name}': node {index} is not a table",
                    code="config_error",
                    exit_code=2,
                )
            data = dict(item)
            if "command" in data and "kind" not in data:
                command = str(data.pop("command"))
                node_id = str(data.pop("id", f"{command}-{index + 1}"))
                nested = data.pop("params", {})
                params = dict(shared_params)
                if isinstance(nested, Mapping):
                    params.update(nested)
                params.update(
                    {
                        key: value
                        for key, value in data.items()
                        if key not in {"id", "kind", "version"}
                    }
                )
                nodes.append(
                    _node_from_command(settings, node_id, command, params)
                )
                continue
            if "kind" not in data:
                raise CliError(
                    f"invalid recipe '{recipe_name}': node {index} needs"
                    " 'kind' or 'command'",
                    code="config_error",
                    exit_code=2,
                )
            if data["kind"] == "retrieval":
                data["kind"] = "retrieve"
            _ = data.setdefault("id", f"node-{index + 1}")
            nodes.append(data)

        edges = raw.get("edges", [])
        if not isinstance(edges, list):
            raise CliError(
                f"invalid recipe '{recipe_name}': edges must be a list",
                code="config_error",
                exit_code=2,
            )
        try:
            workflow = BenchWorkflow.model_validate(
                {"name": recipe_name, "nodes": nodes, "edges": edges}
            )
        except ValueError as exc:
            raise CliError(
                f"invalid recipe '{recipe_name}': {exc}",
                code="config_error",
                exit_code=2,
            ) from exc
        return CompiledRecipe(workflow=workflow, **context_overrides)

    raise CliError(
        f"invalid recipe '{recipe_name}': expected command, stages, or nodes",
        code="config_error",
        exit_code=2,
    )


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
                labels.append(
                    str(node.get("id") or node.get("kind") or node.get("command"))
                )
        return " -> ".join(labels)
    return "?"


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
    settings = _merged(
        ctx.obj,
        plain_flag=plain_flag,
        yes_flag=yes_flag,
        no_input_flag=no_input_flag,
    )
    fmt = _fmt(settings, format_value, json_flag)

    if list_recipes:
        recipes = _cfg(settings.config, "recipes", {})
        if not isinstance(recipes, Mapping):
            recipes = {}
        if fmt == "json":
            _emit_json(
                _envelope(
                    "run",
                    "listed",
                    data={
                        name: _recipe_summary(value)
                        for name, value in recipes.items()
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
            for name, value in recipes.items():
                if isinstance(value, Mapping):
                    table.add_row(str(name), _recipe_summary(value))
            cli_render.console(plain=settings.plain).print(table)
        return

    if recipe is None:
        raise CliError(
            "missing recipe name.",
            hint="Pass a recipe name or use `run --list`.",
            code="usage_error",
            exit_code=2,
        )

    compiled = _compile_recipe(settings, recipe, overrides)
    workflow = compiled.workflow
    selected_out = (
        _path(out_dir, Path.cwd()) or compiled.out_dir or settings.runs_dir
    )
    context = RunContext(
        repo=compiled.repo or _repo(settings),
        questions=compiled.questions or _questions(settings, None),
        out_dir=selected_out,
    )
    try:
        plan = workflow.plan(context)
    except (ValueError, OSError) as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc

    if plan_only or dry_run:
        if fmt == "json":
            _emit_json(
                _envelope(
                    "run", "planned", data=plan.model_dump(mode="json")
                )
            )
        else:
            table = Table(
                box=cli_render.ASCII if settings.plain else cli_render.ROUNDED,
                border_style="cyan",
                header_style="bold cyan",
            )
            for column in (
                "node",
                "kind",
                "model",
                "reqs",
                "tokens",
                "est ($)",
                "upper ($)",
                "priced",
            ):
                table.add_column(column)
            for node in plan.nodes:
                table.add_row(
                    node.node_id,
                    node.kind,
                    node.model or "-",
                    str(node.requests),
                    f"{node.input_tokens:,}",
                    f"${node.estimated_cost_usd:.4f}"
                    if node.price_available
                    else "n/a",
                    f"${node.upper_cost_usd:.4f}"
                    if node.price_available
                    else "n/a",
                    "yes" if node.price_available else "no",
                )
            cli_render.console(plain=settings.plain).print(table)
        return

    if plan.has_unpriced and not allow_unpriced:
        unpriced = [
            node.node_id for node in plan.nodes if not node.price_available
        ]
        raise CliError(
            "Unpriced node(s) cannot be checked against --max-cost:"
            f" {', '.join(unpriced)}.",
            hint="Add pricing to cost.py or pass --allow-unpriced.",
            code="cost_exceeded",
            exit_code=3,
        )

    ceiling = (
        max_cost
        if max_cost is not None
        else float(_cfg(settings.config, "cost.max_usd", 5.0))
    )
    if plan.total_upper_usd > ceiling:
        raise CliError(
            f"Workflow upper-bound cost ${plan.total_upper_usd:.4f} exceeds"
            f" --max-cost ${ceiling:.2f}.",
            hint="Raise --max-cost or reduce corpus/query scope.",
            code="cost_exceeded",
            exit_code=3,
        )

    _confirm_live(settings, f"workflow '{recipe}'")
    try:
        result = workflow.run(context, plan=plan, name=name)
    except WorkflowRunError as exc:
        cause = exc.__cause__
        exit_code = 2 if isinstance(cause, ValueError) else 4
        code = "validation_error" if exit_code == 2 else "provider_error"
        raise CliError(str(exc), code=code, exit_code=exit_code) from exc
    except ProviderAuthError as exc:
        raise CliError(
            str(exc),
            hint="Set the provider key in the environment.",
            code="missing_api_key",
            exit_code=3,
        ) from exc
    except ValueError as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc
    except Exception as exc:
        raise CliError(str(exc), code="provider_error", exit_code=4) from exc

    if fmt == "json":
        _emit_json(
            _envelope(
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


# ---------------------------------------------------------------------------
# rerank and generate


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
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    parent_dir = _run_dir(settings, run)
    parent = runio.load_manifest(parent_dir)
    queries = _load_queries(parent_dir)
    ranked = _load_ranked(parent_dir)
    if not queries:
        raise CliError("parent run has no queries.", code="validation_error", exit_code=2)
    candidate_texts = [
        result.chunk.text
        for query in queries
        for result in sorted(ranked.get(query.id, ()), key=lambda item: item.rank)[:top_k]
    ]
    tokens = sum(cost.estimate_tokens(text) for text in candidate_texts)
    quote = cost.quote("voyage", model, requests=len(queries), input_tokens=tokens)
    ceiling = max_cost if max_cost is not None else float(_cfg(settings.config, "cost.max_usd", 5.0))
    if quote.upper_usd > ceiling:
        raise CliError(
            f"Upper-bound cost ${quote.upper_usd:.4f} exceeds --max-cost ${ceiling:.2f}.",
            hint="Raise --max-cost or rerank fewer candidates.",
            code="cost_exceeded",
            exit_code=3,
        )

    fmt = _fmt(settings, format_value, json_flag)
    if fmt != "json":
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
        if fmt == "json":
            _emit_json(
                _envelope(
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

    _require_key(provider)
    _confirm_live(settings, "rerank")

    try:
        result = RerankRunner().run(
            parent_dir,
            out_dir=_path(out_dir, Path.cwd()) or settings.runs_dir,
            model=model,
            top_k=top_k,
            name=name,
            reranker=LiveReranker(model=model),
            baseline=_baseline_path(settings, baseline),
        )
    except Exception as exc:
        raise CliError(str(exc), code="provider_error", exit_code=4) from exc

    if fmt == "json":
        _emit_json(
            _envelope(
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
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    parent_dir = _run_dir(settings, run)
    parent = runio.load_manifest(parent_dir)
    queries = _load_queries(parent_dir)
    ranked = _load_ranked(parent_dir)
    selected = queries[:modules]
    if not selected:
        raise CliError("parent run has no queries.", code="validation_error", exit_code=2)
    context_size = int(_cfg(settings.config, "generation.context_top_k", 5))
    texts = []
    for query in selected:
        texts.append(query.text)
        texts.extend(
            result.chunk.text
            for result in sorted(ranked.get(query.id, ()), key=lambda item: item.rank)[:context_size]
        )
    tokens = sum(cost.estimate_tokens(text) for text in texts)
    quote = None
    try:
        quote = cost.quote(provider, model, requests=len(selected), input_tokens=tokens)
    except cost.UnknownModelError:
        quote = None
    ceiling = max_cost if max_cost is not None else float(_cfg(settings.config, "cost.max_usd", 5.0))
    if quote is not None and quote.upper_usd > ceiling:
        raise CliError(
            f"Upper-bound cost ${quote.upper_usd:.4f} exceeds --max-cost ${ceiling:.2f}.",
            hint="Raise --max-cost or generate fewer modules.",
            code="cost_exceeded",
            exit_code=3,
        )

    fmt = _fmt(settings, format_value, json_flag)
    if fmt != "json":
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
        if fmt == "json":
            _emit_json(
                _envelope(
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

    _require_key("openai")
    _confirm_live(settings, "generate")

    try:
        result = GenerateRunner().run(
            parent_dir,
            out_dir=_path(out_dir, Path.cwd()) or settings.runs_dir,
            generator=LiveGenerator(model=model),
            modules=modules,
            name=name,
            baseline=_baseline_path(settings, baseline),
        )
    except Exception as exc:
        raise CliError(str(exc), code="provider_error", exit_code=4) from exc

    if fmt == "json":
        _emit_json(
            _envelope(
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


# ---------------------------------------------------------------------------
# doctor


def _check(name: str, ok: bool, detail: str = "", fix: str = "", *, warn: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "status": "ok" if ok else ("warn" if warn else "fail"),
        "detail": detail,
        "fix": "" if ok else fix,
    }


@cli.command()
@common_options
@click.pass_context
def doctor(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
) -> None:
    """Check environment, configuration, and credentials."""
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    checks: list[dict[str, Any]] = []
    checks.append(_check("python", sys.version_info >= (3, 11), sys.version.split()[0], "Use Python 3.11+."))
    for module in ("click", "rich", "loguru", "pydantic", "tiktoken", "tree_sitter"):
        try:
            __import__(module)
            checks.append(_check(module, True, "importable"))
        except Exception as exc:
            checks.append(_check(module, False, str(exc), f"Install {module}."))
    checks.append(
        _check(
            "config",
            True,
            str(settings.config_path) if settings.config_path.exists() else "defaults",
            "Run deepwiki-bench init.",
            warn=not settings.config_path.exists(),
        )
    )
    repo = _repo(settings)
    checks.append(_check("repo", repo.is_dir(), str(repo), "Pass --repo or set bench.repo."))
    questions = _questions(settings, None)
    checks.append(
        _check(
            "questions",
            questions is not None and questions.exists(),
            str(questions) if questions else "not configured",
            "Pass --questions or set queries.path.",
            warn=questions is None,
        )
    )
    runs_dir = settings.runs_dir
    try:
        probe = runs_dir if runs_dir.exists() else runs_dir.parent
        writable = probe.exists() and os.access(probe, os.W_OK)
        checks.append(
            _check(
                "runs-dir",
                bool(writable),
                str(runs_dir),
                "Choose a writable --runs-dir.",
            )
        )
    except OSError as exc:
        checks.append(_check("runs-dir", False, str(exc), "Choose a writable --runs-dir."))
    for key in ("OPENAI_API_KEY", "VOYAGE_API_KEY", "PERPLEXITY_API_KEY"):
        checks.append(
            _check(
                key,
                bool(os.environ.get(key)),
                "set" if os.environ.get(key) else "missing",
                f"Set {key} in the environment.",
                warn=True,
            )
        )

    fmt = _fmt(settings, format_value, json_flag)
    if fmt == "json":
        _emit_json(_envelope("doctor", "succeeded", data={"checks": checks}))
    else:
        cli_render.doctor(checks, plain=settings.plain)
    if any(check["status"] == "fail" for check in checks):
        raise click.exceptions.Exit(1)


# ---------------------------------------------------------------------------
# config


@cli.group()
def config() -> None:
    """Show and validate configuration."""


@config.command("show")
@common_options
@click.pass_context
def config_show(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
) -> None:
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    data = {
        "config": str(settings.config_path),
        "profile": settings.profile,
        "repo": str(_repo(settings)),
        "runs_dir": str(settings.runs_dir),
        "questions": str(_questions(settings, None)) if _questions(settings, None) else None,
        "provider": _cfg(settings.config, "embedding.provider", "voyage-context"),
        "model": _cfg(settings.config, "embedding.model", "voyage-context-4"),
        "chunker": _cfg(settings.config, "chunking.strategy", "cast"),
    }
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("config show", "succeeded", data=data))
        return
    table = Table(box=cli_render.ASCII if settings.plain else cli_render.ROUNDED, border_style="cyan", header_style="bold cyan")
    table.add_column("key")
    table.add_column("value")
    for key, value in data.items():
        table.add_row(key, str(value))
    cli_render.console(plain=settings.plain).print(table)


@config.command("path")
@click.pass_context
def config_path(ctx: click.Context) -> None:
    click.echo(str(ctx.obj.config_path))


@config.command("validate")
@common_options
@click.pass_context
def config_validate(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
) -> None:
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    errors: list[str] = []
    if not _repo(settings).is_dir():
        errors.append(f"repo is not a directory: {_repo(settings)}")
    questions = _questions(settings, None)
    if questions is not None and not questions.exists():
        errors.append(f"questions file not found: {questions}")
    if errors:
        if _fmt(settings, format_value, json_flag) == "json":
            _emit_json(_envelope("config validate", "failed", data={"errors": errors}))
        for error in errors:
            cli_render.console(plain=settings.plain).print(Text(f"x {error}", style="red"))
        raise click.exceptions.Exit(2)
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("config validate", "succeeded", data={"errors": []}))
    else:
        cli_render.console(plain=settings.plain).print(Text("configuration is valid", style="green"))


# ---------------------------------------------------------------------------
# scan and chunks


@cli.command()
@common_options
@click.option("--repo", "repo_override", type=click.Path(path_type=str), default=None)
@click.option("--stride", type=int, default=1)
@click.option("--limit", type=int, default=10)
@click.pass_context
def scan(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
    repo_override: str | None,
    stride: int,
    limit: int,
) -> None:
    """Discover corpus files."""
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    repository = _path(repo_override, Path.cwd()) or _repo(settings)
    try:
        files = discover_files(
            repository,
            suffixes=_suffixes(settings),
            stride=stride,
            exclude=tuple(str(item) for item in _cfg(settings.config, "corpus.exclude", [])),
        )
    except ValueError as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc
    data = {
        "repo": str(repository),
        "files": len(files),
        "bytes": sum(path.stat().st_size for path in files),
        "sample": [str(path.relative_to(repository)) for path in files[:limit]],
    }
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("scan", "succeeded", data=data))
    else:
        cli_render.scan_summary(files, plain=settings.plain)


@cli.group()
def chunks() -> None:
    """Build and inspect chunks."""


@chunks.command("build")
@common_options
@click.option("--repo", "repo_override", type=click.Path(path_type=str), default=None)
@click.option("--chunker", type=click.Choice(["cast", "word"]), default="cast")
@click.option("--budget", type=int, default=1400)
@click.option("--word-budget", type=int, default=350)
@click.option("--word-overlap", type=int, default=100)
@click.option("--out", "out_path", type=click.Path(path_type=str), default=None)
@click.option("--limit", type=int, default=5)
@click.pass_context
def chunks_build(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
    repo_override: str | None,
    chunker: str,
    budget: int,
    word_budget: int,
    word_overlap: int,
    out_path: str | None,
    limit: int,
) -> None:
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    repository = _path(repo_override, Path.cwd()) or _repo(settings)
    try:
        files = discover_files(
            repository,
            suffixes=_suffixes(settings),
            stride=1,
            exclude=tuple(str(item) for item in _cfg(settings.config, "corpus.exclude", [])),
        )
        built = build_corpus(
            repository,
            files=files,
            chunker=build_chunker(
                chunker,
                budget=budget,
                word_budget=word_budget,
                word_overlap=word_overlap,
            ),
        )
    except (ValueError, OSError) as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc
    sizes = [len(chunk.text) for chunk in built.chunks]
    mean_chars = sum(sizes) / len(sizes) if sizes else 0.0
    max_chars = max(sizes) if sizes else 0
    sample = [chunk.model_dump(mode="json") for chunk in built.chunks[:limit]]
    data: dict[str, Any] = {
        "chunks": len(built.chunks),
        "mean_chars": mean_chars,
        "max_chars": max_chars,
        "sample": sample,
    }
    if out_path:
        _ = runio.write_jsonl(out_path, (chunk.model_dump(mode="json") for chunk in built.chunks))
        data["out"] = str(_path(out_path, Path.cwd()))
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("chunks build", "succeeded", data=data))
    else:
        cli_render.chunks_summary(
            chunks=len(built.chunks),
            mean_size=mean_chars,
            max_size=max_chars,
            sample=sample,
            plain=settings.plain,
        )


@chunks.command("show")
@common_options
@click.argument("path", type=click.Path(exists=False))
@click.option("--repo", "repo_override", type=click.Path(path_type=str), default=None)
@click.option("--chunker", type=click.Choice(["cast", "word"]), default="cast")
@click.option("--budget", type=int, default=1400)
@click.option("--word-budget", type=int, default=350)
@click.option("--word-overlap", type=int, default=100)
@click.pass_context
def chunks_show(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
    path: str,
    repo_override: str | None,
    chunker: str,
    budget: int,
    word_budget: int,
    word_overlap: int,
) -> None:
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    repository = _path(repo_override, Path.cwd()) or _repo(settings)
    try:
        source = SourceLoader(repository).load(path)
        built = build_chunker(
            chunker,
            budget=budget,
            word_budget=word_budget,
            word_overlap=word_overlap,
        ).chunk(source)
    except (ValueError, OSError) as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc
    data = {"file": source.path, "chunks": [chunk.model_dump(mode="json") for chunk in built]}
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("chunks show", "succeeded", data=data))
    else:
        for chunk in built:
            body = (
                Text(chunk.text[:4000])
                if settings.plain
                else Syntax(
                    chunk.text[:4000],
                    "rust",
                    line_numbers=True,
                    start_line=chunk.start_line,
                    word_wrap=True,
                )
            )
            cli_render.console(plain=settings.plain).print(
                Panel(
                    body,
                    title=f"{chunk.file}:{chunk.start_line}-{chunk.end_line}",
                    border_style="dim",
                )
            )


# ---------------------------------------------------------------------------
# questions


@cli.group()
def questions() -> None:
    """Validate and audit query sets."""


@questions.command("validate")
@common_options
@click.argument("path", type=click.Path(exists=False))
@click.option("--repo", "repo_override", type=click.Path(path_type=str), default=None)
@click.pass_context
def questions_validate(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
    path: str,
    repo_override: str | None,
) -> None:
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    errors: list[str] = []
    try:
        dataset = QueryDataset.load(path)
    except Exception as exc:
        dataset = None
        errors = [str(exc)]
    repository = _path(repo_override, Path.cwd()) or _repo(settings)
    if dataset is not None:
        loader = SourceLoader(repository)
        seen: set[str] = set()
        for index, query in enumerate(dataset.queries, start=1):
            try:
                source = loader.load(query.target.file)
                if query.target.end_line > source.line_count:
                    errors.append(f"query {index}: target end line {query.target.end_line} exceeds {source.line_count}")
            except (OSError, ValueError) as exc:
                errors.append(f"query {index}: {exc}")
            key = " ".join(query.text.lower().split())
            if key in seen:
                errors.append(f"query {index}: duplicate query text")
            seen.add(key)
    query_count = len(dataset.records) if dataset else 0
    data = {"queries": query_count, "valid": not errors, "errors": errors}
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("questions validate", "succeeded" if not errors else "failed", data=data))
    else:
        cli_render.questions_summary(
            valid=not errors,
            count=query_count,
            errors=errors,
            plain=settings.plain,
        )
    if errors:
        raise click.exceptions.Exit(2)


@questions.command("audit")
@common_options
@click.argument("path", type=click.Path(exists=False))
@click.option("--repo", "repo_override", type=click.Path(path_type=str), default=None)
@click.option("--identifiers", type=click.Choice(["auto", "none"]), default="auto")
@click.option("--strict", is_flag=True, help="Exit 1 on leakage or duplicates.")
@click.pass_context
def questions_audit(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
    path: str,
    repo_override: str | None,
    identifiers_mode: str,
    strict: bool,
) -> None:
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    repository = _path(repo_override, Path.cwd()) or _repo(settings)
    try:
        dataset = QueryDataset.load(path)
    except Exception as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc

    loader = SourceLoader(repository)
    leaks: list[int] = []
    if identifiers_mode == "auto":
        for index, query in enumerate(dataset.queries):
            try:
                source = loader.load(query.target.file)
                lines = source.text.splitlines()[query.target.start_line - 1 : query.target.end_line]
                identifiers = {
                    token
                    for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", "\n".join(lines))
                    if token.lower() not in _RUST_KEYWORDS
                }
            except (OSError, ValueError):
                identifiers = set()
            if any(
                re.search(rf"(?<![A-Za-z0-9_]){re.escape(identifier)}(?![A-Za-z0-9_])", query.text)
                for identifier in identifiers
            ):
                leaks.append(index)

    seen: dict[str, int] = {}
    duplicates: list[int] = []
    for index, record in enumerate(dataset.records):
        key = " ".join(record.query.lower().split())
        if key in seen:
            duplicates.append(index)
        else:
            seen[key] = index

    data = {
        "queries": len(dataset.records),
        "leaks": leaks,
        "duplicates": duplicates,
        "digest": dataset.digest,
    }
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("questions audit", "succeeded", data=data))
    else:
        cli_render.questions_summary(
            valid=True,
            count=len(dataset.records),
            errors=[],
            leaks=leaks,
            duplicates=duplicates,
            plain=settings.plain,
        )
    if strict and (leaks or duplicates):
        raise click.exceptions.Exit(1)


# ---------------------------------------------------------------------------
# runs and report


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
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    rows: list[dict[str, Any]] = []
    for run_dir in runio.list_run_dirs(settings.runs_dir)[:limit]:
        try:
            manifest = runio.load_manifest(run_dir)
        except Exception:
            continue
        if recipe and manifest.get("recipe") != recipe:
            continue
        metrics = manifest.get("metrics", {})
        headline = ""
        if isinstance(metrics, dict) and metrics:
            name = next((key for key in ("recall@5", "mrr") if key in metrics), next(iter(metrics)))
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
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("runs list", "succeeded", data={"runs": rows}))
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
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    try:
        manifest = runio.load_manifest(settings.runs_dir / run if not Path(run).exists() else run)
    except Exception as exc:
        raise CliError(f"cannot read run: {exc}", code="validation_error", exit_code=2) from exc
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("runs show", "succeeded", run_id=manifest.get("run_id"), data=manifest))
        return
    table = Table(box=cli_render.ASCII if settings.plain else cli_render.ROUNDED, border_style="cyan", header_style="bold cyan")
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
            intervals={key: tuple(value) for key, value in manifest.get("intervals", {}).items()},
            baseline={},
            explain=False,
            plain=settings.plain,
        )
    artifacts = manifest.get("artifacts", [])
    if isinstance(artifacts, list) and artifacts:
        table = Table(box=cli_render.ASCII if settings.plain else cli_render.ROUNDED, border_style="dim", header_style="bold")
        table.add_column("artifact")
        table.add_column("bytes", justify="right")
        for item in artifacts:
            table.add_row(str(item.get("name", "")), f"{int(item.get('bytes', 0)):,}")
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
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    run_dir = _run_dir(settings, run)
    if not settings.yes:
        if settings.no_input or not sys.stdin.isatty():
            raise CliError(
                "delete requires confirmation.",
                hint="Pass --yes to delete non-interactively.",
                code="consent_required",
                exit_code=3,
            )
        if not click.confirm(f"Delete {run_dir}?", default=False, err=True):
            raise CliError("cancelled.", code="cancelled", exit_code=3)
    shutil.rmtree(run_dir)
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("runs delete", "succeeded", data={"deleted": str(run_dir)}))
    else:
        cli_render.console(plain=settings.plain).print(Text(f"deleted {run_dir}", style="green"))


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
        raise CliError("report does not accept --format.", code="usage_error", exit_code=2)
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    run_dir = Path(run)
    if not run_dir.exists():
        run_dir = settings.runs_dir / run
    if not run_dir.is_dir():
        raise CliError(f"run not found: {run}", code="validation_error", exit_code=2)
    target = Path(out_path) if out_path else run_dir / "report.html"
    if out_path or not target.exists():
        manifest = runio.load_manifest(run_dir)
        metrics_path = run_dir / "metrics.json"
        metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.exists() else {}
        per_query: dict[str, dict[str, float]] = {}
        per_query_path = run_dir / "per_query.csv"
        if per_query_path.exists():
            import csv

            with per_query_path.open(encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    query_id = str(row.pop("query_id"))
                    per_query[query_id] = {
                        key: float(value) for key, value in row.items() if value not in ("", None)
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
            intervals={key: tuple(value) for key, value in metrics_payload.get("intervals", {}).items()},
            per_query=per_query,
            query_text=query_text,
            out_path=target,
        )
        if not out_path:
            reference = runio.artifact_ref(run_dir, target)
            artifacts = [
                item for item in manifest.get("artifacts", []) if item.get("name") != "report.html"
            ]
            artifacts.append(reference)
            manifest["artifacts"] = artifacts
            _ = runio.write_json(run_dir / "manifest.json", manifest)
    if open_browser:
        _ = webbrowser.open(target.resolve().as_uri())
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("report", "succeeded", data={"report": str(target)}))
    else:
        cli_render.console(plain=settings.plain).print(str(target))


# ---------------------------------------------------------------------------
# inspect


@cli.group()
def inspect() -> None:
    """Inspect a query, chunk, or source span."""


@inspect.command("query")
@common_options
@click.argument("run")
@click.argument("query_id")
@click.option("--top", type=int, default=10)
@click.pass_context
def inspect_query_cmd(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
    run: str,
    query_id: str,
    top: int,
) -> None:
    """Show a query, its target, and its top hits."""
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    run_dir = _run_dir(settings, run)
    try:
        info = inspect_query(run_dir, query_id, top=top)
    except ValueError as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc

    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(
            _envelope(
                "inspect query",
                "succeeded",
                data={
                    "query": info.query.model_dump(mode="json"),
                    "total_hits": info.total_hits,
                    "hits": [
                        {
                            "rank": hit.rank,
                            "score": hit.score,
                            "strict_hit": hit.strict_hit,
                            "first_line_hit": hit.first_line_hit,
                            "chunk": hit.chunk.model_dump(mode="json"),
                        }
                        for hit in info.hits
                    ],
                },
            )
        )
        return

    console = cli_render.console(plain=settings.plain)
    console.print(
        Panel(
            Text(info.query.text),
            title=f"{info.query.id} | target {info.query.target.file}:{info.query.target.start_line}-{info.query.target.end_line}",
            border_style="cyan",
        )
    )
    for hit in info.hits:
        badge = "strict" if hit.strict_hit else "first-line" if hit.first_line_hit else "miss"
        body = (
            Text(hit.chunk.text[:4000])
            if settings.plain
            else Syntax(hit.chunk.text[:4000], "rust", line_numbers=True, start_line=hit.chunk.start_line)
        )
        console.print(
            Panel(
                body,
                title=f"#{hit.rank} score={hit.score:.3f} {badge} | {hit.chunk.file}:{hit.chunk.start_line}-{hit.chunk.end_line}",
                border_style="green" if hit.strict_hit else "dim",
            )
        )


@inspect.command("chunk")
@common_options
@click.argument("run")
@click.argument("chunk_ref")
@click.pass_context
def inspect_chunk_cmd(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
    run: str,
    chunk_ref: str,
) -> None:
    """Show a chunk and its exact source excerpt."""
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    run_dir = _run_dir(settings, run)
    try:
        info = inspect_chunk(run_dir, chunk_ref, repo=settings.repo)
    except ValueError as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc

    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(
            _envelope(
                "inspect chunk",
                "succeeded",
                data={
                    "chunk_index": info.chunk_index,
                    "chunk": info.chunk.model_dump(mode="json"),
                    "source_path": str(info.source_path),
                    "start_line": info.start_line,
                    "end_line": info.end_line,
                    "source_excerpt": info.source_excerpt,
                },
            )
        )
        return

    console = cli_render.console(plain=settings.plain)
    numbered = _numbered(info.source_excerpt, info.start_line)
    body = Text(numbered) if settings.plain else Syntax(numbered, "rust", line_numbers=False)
    console.print(
        Panel(
            body,
            title=f"chunk-{info.chunk_index:04d} | {info.chunk.file}:{info.start_line}-{info.end_line}",
            border_style="cyan",
        )
    )


@inspect.command("source")
@common_options
@click.argument("path")
@click.option("--start", type=int, default=1)
@click.option("--end", type=int, default=None)
@click.option("--context", type=int, default=0)
@click.pass_context
def inspect_source_cmd(
    ctx: click.Context,
    json_flag: bool,
    format_value: str | None,
    plain_flag: bool,
    yes_flag: bool,
    no_input_flag: bool,
    path: str,
    start: int,
    end: int | None,
    context: int,
) -> None:
    """Show an exact source excerpt."""
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    repo = settings.repo or Path.cwd()
    target = Path(path)
    absolute = target if target.is_absolute() else repo / target
    try:
        line_count = len(absolute.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError as exc:
        raise CliError(f"cannot read source file: {exc}", code="validation_error", exit_code=2) from exc
    selected_end = end if end is not None else line_count
    try:
        excerpt = source_excerpt(repo, path, start, selected_end, context=context)
    except ValueError as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc
    low = max(1, start - context)
    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(
            _envelope(
                "inspect source",
                "succeeded",
                data={
                    "path": str(absolute),
                    "start_line": low,
                    "end_line": min(line_count, selected_end + context),
                    "text": excerpt,
                },
            )
        )
    else:
        numbered = _numbered(excerpt, low)
        body = Text(numbered) if settings.plain else Syntax(numbered, "rust", line_numbers=False)
        cli_render.console(plain=settings.plain).print(
            Panel(body, title=f"{path}:{low}-{min(line_count, selected_end + context)}", border_style="cyan")
        )


def _numbered(text: str, start_line: int) -> str:
    return "\n".join(f"{start_line + offset:>5}  {line}" for offset, line in enumerate(text.splitlines()))


# ---------------------------------------------------------------------------
# purity and compare


def _run_dir(settings: Settings, run: str) -> Path:
    path = Path(run)
    if not path.exists():
        path = settings.runs_dir / run
    if not path.is_dir():
        raise CliError(f"run not found: {run}", code="validation_error", exit_code=2)
    return path


def _load_queries(run_dir: Path) -> list[Query]:
    path = run_dir / "queries.jsonl"
    if not path.exists():
        raise CliError(f"run has no queries.jsonl: {run_dir}", code="validation_error", exit_code=2)
    return [Query.model_validate(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _load_ranked(run_dir: Path) -> dict[str, list[RankedResult]]:
    path = run_dir / "ranked.jsonl"
    if not path.exists():
        raise CliError(f"run has no ranked.jsonl: {run_dir}", code="validation_error", exit_code=2)
    grouped: dict[str, list[RankedResult]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        result = RankedResult.model_validate(json.loads(line))
        grouped.setdefault(result.query_id, []).append(result)
    return grouped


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
    settings = _merged(
        ctx.obj,
        plain_flag=plain_flag,
        yes_flag=yes_flag,
        no_input_flag=no_input_flag,
    )
    run_dir = _run_dir(settings, run)
    selected_k = k_values or (1, 5, 10)
    try:
        result = PurityRunner().run(
            run_dir,
            out_dir=_path(out_dir, Path.cwd()) or settings.runs_dir,
            k_values=selected_k,
            tokenizer=tokenizer,
            name=name,
            baseline=_baseline_path(settings, baseline),
        )
    except ValueError as exc:
        raise CliError(str(exc), code="validation_error", exit_code=2) from exc

    _check_fail_under(fail_under, result.metrics)
    baseline_metrics = {
        key: float(value)
        for key, value in result.manifest.get("baseline", {})
        .get("metrics", {})
        .items()
        if isinstance(value, (int, float))
    }

    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(
            _envelope(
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
            [
                str(item["name"])
                for item in result.manifest.get("artifacts", [])
            ]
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
    settings = _merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
    dir_a = _run_dir(settings, run_a)
    dir_b = _run_dir(settings, run_b)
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
            raise CliError(
                f"cannot gate on unshared metric: {fail_if_worse}",
                code="usage_error",
                exit_code=2,
            )
        delta = compared_metrics[fail_if_worse]["delta"]
        if not _metric_improved(fail_if_worse, delta):
            raise CliError(
                f"gate failed: {fail_if_worse} moved by {delta:+.3f}",
                code="gate_failed",
                exit_code=1,
            )

    if _fmt(settings, format_value, json_flag) == "json":
        _emit_json(_envelope("compare", "succeeded", data=data))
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
                compared_metrics[name]["delta"] != 0 and not _metric_improved(name, compared_metrics[name]["delta"])
                for name in names
            )
            cli_render.console(plain=settings.plain).print(
                Text(
                    f"B improves {wins} metric(s), regresses {losses}, ties {len(names) - wins - losses}.",
                    style="dim",
                )
            )


# ---------------------------------------------------------------------------
# completion


@cli.command("completion")
@click.argument("shell", type=click.Choice(["bash", "zsh", "fish", "powershell"]), required=False)
def completion(shell: str | None) -> None:
    """Print a shell completion script."""
    from click.shell_completion import BashComplete, FishComplete, PowerShellComplete, ZshComplete

    selected = shell or ("powershell" if os.name == "nt" else "bash")
    classes = {
        "bash": BashComplete,
        "zsh": ZshComplete,
        "fish": FishComplete,
        "powershell": PowerShellComplete,
    }
    click.echo(classes[selected](cli, {}, "deepwiki-bench", "_DEEPWIKI_BENCH_COMPLETE").source())


# ---------------------------------------------------------------------------
# init


CONFIG_TEMPLATE = """# DeepWiki Bench configuration
[bench]
repo = {repo}
runs_dir = "runs"

[corpus]
extensions = [".rs"]
exclude = ["target/**", ".git/**"]
stride = 1

[chunking]
strategy = "cast"
budget = 1400
word_budget = 350
word_overlap = 100

[queries]
path = {questions}
k = [1, 5, 10]

[embedding]
provider = "voyage-context"
model = "voyage-context-4"
dimensions = 1024

[cost]
max_usd = 5.0

[output]
report = true

[profiles.ci]
format = "json"
yes = true
max_usd = 20.0
"""


@cli.command()
@click.option("--repo", "repo_value", type=click.Path(path_type=str), default=None)
@click.option("--questions", "questions_value", type=click.Path(path_type=str), default=None)
@click.option("--force", is_flag=True)
@click.option("--no-input", "no_input_flag", is_flag=True)
@click.pass_context
def init(
    ctx: click.Context,
    repo_value: str | None,
    questions_value: str | None,
    force: bool,
    no_input_flag: bool,
) -> None:
    """Create a bench.toml."""
    settings = replace(ctx.obj, no_input=ctx.obj.no_input or no_input_flag)
    target = settings.config_path
    if target.exists() and not force:
        raise CliError(
            f"config already exists: {target}",
            hint="Pass --force to overwrite.",
            code="config_error",
            exit_code=2,
        )
    repo = repo_value or (str(settings.repo) if settings.repo else None)
    questions = questions_value or (str(_questions(settings, None)) if _questions(settings, None) else None)
    if repo is None and settings.no_input:
        raise CliError("--repo is required with --no-input.", code="usage_error", exit_code=2)
    if repo is None:
        repo = click.prompt("Repository path")
    if questions is None and not settings.no_input:
        questions = click.prompt("Questions path", default="", show_default=False) or None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        CONFIG_TEMPLATE.format(
            repo=json.dumps(str(Path(repo).expanduser().resolve())),
            questions=json.dumps(str(Path(questions).expanduser().resolve())) if questions else '""',
        ),
        encoding="utf-8",
    )
    cli_render.console(plain=settings.plain).print(Text(f"wrote {target}", style="green"))
    cli_render.console(plain=settings.plain).print(
        Text("Next  deepwiki-bench doctor", style="dim")
    )


# ---------------------------------------------------------------------------
# results command group (ADR 0001)
# ---------------------------------------------------------------------------


@cli.group("results")
def results_group() -> None:
    """Manage hierarchical benchmark results and documentation indexes."""


@results_group.command("publish")
@click.argument("workflow_run_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--repo", required=True, help="Target codebase slug (e.g. codex-rs).")
@click.option("--campaign", required=True, help="Research question slug (e.g. decider-quality).")
@click.option("--experiment", required=True, help="Experiment comparison slug (e.g. packed-vs-pointwise).")
@click.option("--variant", required=True, help="Configuration variant slug (e.g. voyage-context-4__pplx).")
@click.option("--run-id", help="Explicit run ID (defaults to YYYY-MM-DDTHHMMZ).")
@click.option("--notes", help="Human-readable run notes.")
@click.option("--questions", type=click.Path(exists=True, dir_okay=False, path_type=Path), help="Dataset questions path.")
@click.option("--artifact-root", type=click.Path(path_type=Path), help="Custom artifact directory root.")
@click.option("--root", type=click.Path(path_type=Path), default=Path("docs/bench-results"), help="Bench results root directory.")
@click.option("--archive-artifacts/--no-archive-artifacts", default=True, help="Archive raw runs into gitignored store.")
@click.option("--force", is_flag=True, help="Overwrite existing run if ID collides.")
@click.pass_context
def results_publish(
    ctx: click.Context,
    workflow_run_dir: Path,
    repo: str,
    campaign: str,
    experiment: str,
    variant: str,
    run_id: str | None,
    notes: str | None,
    questions: Path | None,
    artifact_root: Path | None,
    root: Path,
    archive_artifacts: bool,
    force: bool,
) -> None:
    """Publish a completed workflow run into the bench-results hierarchy."""
    from . import results

    settings: Settings = ctx.obj
    try:
        published_dir = results.publish_run(
            workflow_run_dir,
            root=root,
            repo=repo,
            campaign=campaign,
            experiment=experiment,
            variant=variant,
            run_id=run_id,
            notes=notes,
            questions=questions,
            artifact_root=artifact_root,
            archive_artifacts=archive_artifacts,
            force=force,
        )
        cli_render.console(plain=settings.plain).print(Text(f"Published run to {published_dir}", style="green"))
    except results.ResultsError as exc:
        raise CliError(str(exc), code="results_error", exit_code=2)


@results_group.command("index")
@click.option("--root", type=click.Path(path_type=Path), default=Path("docs/bench-results"), help="Bench results root directory.")
@click.option("--check", is_flag=True, help="Exit 1 if any generated indexes are stale.")
@click.pass_context
def results_index(ctx: click.Context, root: Path, check: bool) -> None:
    """Regenerate AGENTS.md, INDEX.md, and index.json across the hierarchy."""
    from . import results

    settings: Settings = ctx.obj
    stale = results.index_results(root, check=check)
    if check:
        if stale:
            for s in stale:
                click.echo(f"STALE: {s}", err=True)
            raise CliError(f"{len(stale)} index file(s) are stale. Run 'deepwiki-bench results index' to update.", code="stale_index", exit_code=1)
        cli_render.console(plain=settings.plain).print(Text("All bench-results indexes are up to date.", style="green"))
    else:
        cli_render.console(plain=settings.plain).print(Text(f"Indexed results under {root}", style="green"))


# ---------------------------------------------------------------------------
# entry point


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                _ = reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    args = list(argv) if argv is not None else sys.argv[1:]
    json_requested = "--json" in args
    debug = "--debug" in args
    try:
        result = cli.main(args=args, standalone_mode=False, prog_name="deepwiki-bench")
        return int(result) if isinstance(result, int) else 0
    except click.ClickException as exc:
        if json_requested:
            _emit_json(
                {
                    "schema_version": 1,
                    "command": "cli",
                    "status": "failed",
                    "error": {
                        "code": getattr(exc, "code", "usage_error"),
                        "message": str(exc),
                        "hint": getattr(exc, "hint", None),
                    },
                }
            )
        elif "--plain" in args or not sys.stderr.isatty():
            click.echo(f"error: {exc}", err=True)
            hint = getattr(exc, "hint", None)
            if hint:
                click.echo(f"hint: {hint}", err=True)
        else:
            exc.show()
        return int(exc.exit_code)
    except click.exceptions.Exit as exc:
        return int(exc.exit_code)
    except click.Abort:
        return 130
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if json_requested:
            _emit_json(
                {
                    "schema_version": 1,
                    "command": "cli",
                    "status": "failed",
                    "error": {"code": "internal_error", "message": str(exc), "hint": None},
                }
            )
        else:
            console = cli_render.error_console(plain="--plain" in args)
            if debug:
                console.print_exception()
            else:
                console.print(Panel(Text(str(exc), style="red"), title="error", border_style="red"))
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
