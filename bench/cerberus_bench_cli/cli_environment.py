"""Click commands for bench configuration and environment checks."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from typing import Any

import click
from rich.table import Table
from rich.text import Text

# pyrefly: ignore[missing-import]
from cerberus_bench_cli import cli_render


def _check(
    name: str,
    ok: bool,
    detail: str = "",
    fix: str = "",
    *,
    warn: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "status": "ok" if ok else ("warn" if warn else "fail"),
        "detail": detail,
        "fix": "" if ok else fix,
    }


def register_environment_commands(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    repo: Callable[..., Any],
    questions: Callable[..., Any],
    cfg: Callable[..., Any],
    fmt: Callable[..., Any],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
) -> None:
    """Attach doctor and config commands to the main CLI."""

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
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        checks: list[dict[str, Any]] = []
        checks.append(
            _check("python", sys.version_info >= (3, 11), sys.version.split()[0], "Use Python 3.11+.")
        )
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
                "Run cerberus-bench init.",
                warn=not settings.config_path.exists(),
            )
        )
        repository = repo(settings)
        checks.append(
            _check("repo", repository.is_dir(), str(repository), "Pass --repo or set bench.repo.")
        )
        query_file = questions(settings, None)
        checks.append(
            _check(
                "questions",
                query_file is not None and query_file.exists(),
                str(query_file) if query_file else "not configured",
                "Pass --questions or set queries.path.",
                warn=query_file is None,
            )
        )
        runs_dir = settings.runs_dir
        try:
            probe = runs_dir if runs_dir.exists() else runs_dir.parent
            writable = probe.exists() and os.access(probe, os.W_OK)
            checks.append(
                _check("runs-dir", bool(writable), str(runs_dir), "Choose a writable --runs-dir.")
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

        output_format = fmt(settings, format_value, json_flag)
        if output_format == "json":
            emit_json(envelope("doctor", "succeeded", data={"checks": checks}))
        else:
            cli_render.doctor(checks, plain=settings.plain)
        if any(check["status"] == "fail" for check in checks):
            raise click.exceptions.Exit(1)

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
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        question_file = questions(settings, None)
        data = {
            "config": str(settings.config_path),
            "profile": settings.profile,
            "repo": str(repo(settings)),
            "runs_dir": str(settings.runs_dir),
            "questions": str(question_file) if question_file else None,
            "provider": cfg(settings.config, "embedding.provider", "voyage-context"),
            "model": cfg(settings.config, "embedding.model", "voyage-context-4"),
            "chunker": cfg(settings.config, "chunking.strategy", "cast"),
        }
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("config show", "succeeded", data=data))
            return
        table = Table(
            box=cli_render.ASCII if settings.plain else cli_render.ROUNDED,
            border_style="cyan",
            header_style="bold cyan",
        )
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
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        errors: list[str] = []
        repository = repo(settings)
        if not repository.is_dir():
            errors.append(f"repo is not a directory: {repository}")
        question_file = questions(settings, None)
        if question_file is not None and not question_file.exists():
            errors.append(f"questions file not found: {question_file}")
        if errors:
            if fmt(settings, format_value, json_flag) == "json":
                emit_json(envelope("config validate", "failed", data={"errors": errors}))
            for error in errors:
                cli_render.console(plain=settings.plain).print(Text(f"x {error}", style="red"))
            raise click.exceptions.Exit(2)
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("config validate", "succeeded", data={"errors": []}))
        else:
            cli_render.console(plain=settings.plain).print(
                Text("configuration is valid", style="green")
            )
