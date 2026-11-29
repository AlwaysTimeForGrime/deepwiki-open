"""Click command tree for the DeepWiki evaluation bench."""

from __future__ import annotations

import json
import os
import sys
import tomllib
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import click
from rich.panel import Panel
from rich.text import Text

from deepwiki_bench.logging_setup import setup_logging
from deepwiki_bench.models import Query, RankedResult
from deepwiki_bench.recipes import CompiledRecipe, RecipeError, compile_recipe
from deepwiki_bench_cli import cli_render
from deepwiki_bench_cli.cli_bootstrap import register_bootstrap_commands
from deepwiki_bench_cli.cli_corpus import register_corpus_commands
from deepwiki_bench_cli.cli_environment import register_environment_commands
from deepwiki_bench_cli.cli_evaluation import register_evaluation_commands
from deepwiki_bench_cli.cli_inspect import register_inspect_commands
from deepwiki_bench_cli.cli_postprocess import register_postprocess_commands
from deepwiki_bench_cli.cli_questions import register_questions_commands
from deepwiki_bench_cli.cli_recipe import register_recipe_command
from deepwiki_bench_cli.cli_report import register_report_command
from deepwiki_bench_cli.cli_results import register_results_commands
from deepwiki_bench_cli.cli_retrieve import register_retrieve_command
from deepwiki_bench_cli.cli_runs import register_run_commands

FORMATS = ("table", "json", "jsonl", "csv")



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
        _ = file  # Click-compatible signature; Rich chooses the error stream.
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


def _run_dir(settings: Settings, run: str) -> Path:
    path = Path(run)
    if not path.exists():
        path = settings.runs_dir / run
    if not path.is_dir():
        raise CliError(f"run not found: {run}", code="validation_error", exit_code=2)
    return path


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


register_retrieve_command(
    cli,
    common_options=common_options,
    merged=_merged,
    fmt=_fmt,
    path=_path,
    repo=_repo,
    cfg=_cfg,
    provider_defaults=_provider_defaults,
    questions_path=_questions,
    baseline_path=_baseline_path,
    require_key=_require_key,
    emit_json=_emit_json,
    envelope=_envelope,
    check_fail_under=_check_fail_under,
    cli_error=CliError,
)


def _load_queries(run_dir: Path) -> list[Query]:
    path = run_dir / "queries.jsonl"
    if not path.exists():
        raise CliError(
            f"run has no queries.jsonl: {run_dir}",
            code="validation_error",
            exit_code=2,
        )
    return [
        Query.model_validate(json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _load_ranked(run_dir: Path) -> dict[str, list[RankedResult]]:
    path = run_dir / "ranked.jsonl"
    if not path.exists():
        raise CliError(
            f"run has no ranked.jsonl: {run_dir}",
            code="validation_error",
            exit_code=2,
        )
    grouped: dict[str, list[RankedResult]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        result = RankedResult.model_validate(json.loads(line))
        grouped.setdefault(result.query_id, []).append(result)
    return grouped


# ---------------------------------------------------------------------------
# recipes and the workflow kernel


def _compile_recipe(
    settings: Settings,
    recipe_name: str,
    overrides: tuple[str, ...] = (),
) -> CompiledRecipe:
    try:
        return compile_recipe(settings.config, settings.config_path, recipe_name, overrides)
    except RecipeError as exc:
        message = str(exc).replace("invalid recipe override path:", "invalid --set path:")
        message = message.replace("invalid recipe override:", "invalid --set override:")
        hint = exc.hint
        if message.startswith("unknown recipe:"):
            hint = "Run `deepwiki-bench run --list` to see configured recipes."
        raise CliError(message, hint=hint, code=exc.code, exit_code=exc.exit_code) from exc


register_recipe_command(
    cli,
    common_options=common_options,
    merged=_merged,
    fmt=_fmt,
    cfg=_cfg,
    path=_path,
    repo=_repo,
    questions=_questions,
    confirm_live=_confirm_live,
    compile_recipe=_compile_recipe,
    cli_error=CliError,
    emit_json=_emit_json,
    envelope=_envelope,
)


register_postprocess_commands(
    cli,
    common_options=common_options,
    merged=_merged,
    resolve_run_dir=_run_dir,
    load_queries=_load_queries,
    load_ranked=_load_ranked,
    cfg=_cfg,
    fmt=_fmt,
    path=_path,
    baseline_path=_baseline_path,
    require_key=_require_key,
    confirm_live=_confirm_live,
    emit_json=_emit_json,
    envelope=_envelope,
    cli_error=CliError,
)


# ---------------------------------------------------------------------------
# doctor and config commands
# ---------------------------------------------------------------------------

register_environment_commands(
    cli,
    common_options=common_options,
    merged=_merged,
    repo=_repo,
    questions=_questions,
    cfg=_cfg,
    fmt=_fmt,
    emit_json=_emit_json,
    envelope=_envelope,
)


register_corpus_commands(
    cli,
    common_options=common_options,
    merged=_merged,
    resolve_path=_path,
    repo=_repo,
    suffixes=_suffixes,
    cfg=_cfg,
    fmt=_fmt,
    emit_json=_emit_json,
    envelope=_envelope,
    cli_error=CliError,
)


register_questions_commands(
    cli,
    common_options=common_options,
    merged=_merged,
    repository=_repo,
    resolve_path=_path,
    fmt=_fmt,
    emit_json=_emit_json,
    envelope=_envelope,
    cli_error=CliError,
)


# ---------------------------------------------------------------------------
# runs and report
# ---------------------------------------------------------------------------

register_run_commands(
    cli,
    common_options=common_options,
    merged=_merged,
    resolve_run_dir=_run_dir,
    fmt=_fmt,
    emit_json=_emit_json,
    envelope=_envelope,
    cli_error=CliError,
)


register_report_command(
    cli,
    common_options=common_options,
    merged=_merged,
    fmt=_fmt,
    emit_json=_emit_json,
    envelope=_envelope,
    cli_error=CliError,
)

# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------

register_inspect_commands(
    cli,
    common_options=common_options,
    merged=_merged,
    resolve_run_dir=_run_dir,
    fmt=_fmt,
    emit_json=_emit_json,
    envelope=_envelope,
    cli_error=CliError,
)

register_evaluation_commands(
    cli,
    common_options=common_options,
    merged=_merged,
    resolve_run_dir=_run_dir,
    path=_path,
    baseline_path=_baseline_path,
    check_fail_under=_check_fail_under,
    fmt=_fmt,
    emit_json=_emit_json,
    envelope=_envelope,
    cli_error=CliError,
)

# bootstrap commands

register_bootstrap_commands(cli, cli_error=CliError, questions_path=_questions)


# ---------------------------------------------------------------------------
# results command group (ADR 0001)
# ---------------------------------------------------------------------------

register_results_commands(cli, CliError)

# ---------------------------------------------------------------------------
# entry point


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with suppress(OSError, ValueError):
                _ = reconfigure(encoding="utf-8", errors="replace")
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
