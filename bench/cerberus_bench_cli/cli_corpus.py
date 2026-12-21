"""Click commands for discovering and building corpus chunks."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text

# pyrefly: ignore[missing-import]
from cerberus_bench import runio
# pyrefly: ignore[missing-import]
from cerberus_bench.chunking import build_chunker
# pyrefly: ignore[missing-import]
from cerberus_bench.corpus import build_corpus, discover_files
# pyrefly: ignore[missing-import]
from cerberus_bench.source import SourceLoader
# pyrefly: ignore[missing-import]
from cerberus_bench_cli import cli_render


def register_corpus_commands(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    resolve_path: Callable[..., Path | None],
    repo: Callable[..., Path],
    suffixes: Callable[..., tuple[str, ...]],
    cfg: Callable[..., Any],
    fmt: Callable[..., str],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach corpus discovery and chunk commands to the main CLI."""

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
        settings = merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
        repository = resolve_path(repo_override, Path.cwd()) or repo(settings)
        try:
            files = discover_files(
                repository,
                suffixes=suffixes(settings),
                stride=stride,
                exclude=tuple(str(item) for item in cfg(settings.config, "corpus.exclude", [])),
            )
        except ValueError as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc
        data = {
            "repo": str(repository),
            "files": len(files),
            "bytes": sum(item.stat().st_size for item in files),
            "sample": [str(item.relative_to(repository)) for item in files[:limit]],
        }
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("scan", "succeeded", data=data))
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
        settings = merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
        repository = resolve_path(repo_override, Path.cwd()) or repo(settings)
        try:
            files = discover_files(
                repository,
                suffixes=suffixes(settings),
                stride=1,
                exclude=tuple(str(item) for item in cfg(settings.config, "corpus.exclude", [])),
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
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc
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
            data["out"] = str(resolve_path(out_path, Path.cwd()))
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("chunks build", "succeeded", data=data))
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
        settings = merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
        repository = resolve_path(repo_override, Path.cwd()) or repo(settings)
        try:
            source = SourceLoader(repository).load(path)
            built = build_chunker(
                chunker,
                budget=budget,
                word_budget=word_budget,
                word_overlap=word_overlap,
            ).chunk(source)
        except (ValueError, OSError) as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc
        data = {"file": source.path, "chunks": [chunk.model_dump(mode="json") for chunk in built]}
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("chunks show", "succeeded", data=data))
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
