"""Click commands for inspecting queries, chunks, and source spans."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text

# pyrefly: ignore[missing-import]
from cerberus_bench.inspection import inspect_chunk, inspect_query, source_excerpt
# pyrefly: ignore[missing-import]
from cerberus_bench_cli import cli_render


def _numbered(text: str, start_line: int) -> str:
    return "\n".join(
        f"{start_line + offset:>5}  {line}"
        for offset, line in enumerate(text.splitlines())
    )


def register_inspect_commands(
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
    """Attach the inspect command group to the main CLI."""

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
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        run_dir = resolve_run_dir(settings, run)
        try:
            info = inspect_query(run_dir, query_id, top=top)
        except ValueError as exc:
            raise cli_error(
                str(exc), code="validation_error", exit_code=2
            ) from exc

        if fmt(settings, format_value, json_flag) == "json":
            emit_json(
                envelope(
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
                title=(
                    f"{info.query.id} | target "
                    f"{info.query.target.file}:{info.query.target.start_line}-"
                    f"{info.query.target.end_line}"
                ),
                border_style="cyan",
            )
        )
        for hit in info.hits:
            badge = "strict" if hit.strict_hit else "first-line" if hit.first_line_hit else "miss"
            body = (
                Text(hit.chunk.text[:4000])
                if settings.plain
                else Syntax(
                    hit.chunk.text[:4000],
                    "rust",
                    line_numbers=True,
                    start_line=hit.chunk.start_line,
                )
            )
            console.print(
                Panel(
                    body,
                    title=(
                        f"#{hit.rank} score={hit.score:.3f} {badge} | "
                        f"{hit.chunk.file}:{hit.chunk.start_line}-{hit.chunk.end_line}"
                    ),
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
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        run_dir = resolve_run_dir(settings, run)
        try:
            info = inspect_chunk(run_dir, chunk_ref, repo=settings.repo)
        except ValueError as exc:
            raise cli_error(
                str(exc), code="validation_error", exit_code=2
            ) from exc

        if fmt(settings, format_value, json_flag) == "json":
            emit_json(
                envelope(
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
                title=(
                    f"chunk-{info.chunk_index:04d} | "
                    f"{info.chunk.file}:{info.start_line}-{info.end_line}"
                ),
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
        settings = merged(
            ctx.obj,
            plain_flag=plain_flag,
            yes_flag=yes_flag,
            no_input_flag=no_input_flag,
        )
        repo = settings.repo or Path.cwd()
        target = Path(path)
        absolute = target if target.is_absolute() else repo / target
        try:
            line_count = len(
                absolute.read_text(encoding="utf-8", errors="replace").splitlines()
            )
        except OSError as exc:
            raise cli_error(
                f"cannot read source file: {exc}",
                code="validation_error",
                exit_code=2,
            ) from exc
        selected_end = end if end is not None else line_count
        try:
            excerpt = source_excerpt(repo, path, start, selected_end, context=context)
        except ValueError as exc:
            raise cli_error(
                str(exc), code="validation_error", exit_code=2
            ) from exc
        low = max(1, start - context)
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(
                envelope(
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
                Panel(
                    body,
                    title=f"{path}:{low}-{min(line_count, selected_end + context)}",
                    border_style="cyan",
                )
            )
