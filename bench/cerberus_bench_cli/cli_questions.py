"""Click commands for validating and auditing query sets."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

# pyrefly: ignore[missing-import]
from cerberus_bench.queries import QueryDataset
# pyrefly: ignore[missing-import]
from cerberus_bench.source import SourceLoader
# pyrefly: ignore[missing-import]
from cerberus_bench_cli import cli_render

_RUST_KEYWORDS = {
    "as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum",
    "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod",
    "move", "mut", "pub", "ref", "return", "self", "static", "struct", "super", "trait",
    "true", "type", "unsafe", "use", "where", "while", "with", "yield",
}


def register_questions_commands(
    cli: click.Group,
    *,
    common_options: Callable[..., Any],
    merged: Callable[..., Any],
    repository: Callable[..., Path],
    resolve_path: Callable[..., Path | None],
    fmt: Callable[..., str],
    emit_json: Callable[..., Any],
    envelope: Callable[..., Any],
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach query-set validation and audit commands to the main CLI."""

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
        settings = merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
        errors: list[str] = []
        try:
            dataset = QueryDataset.load(path)
        except Exception as exc:
            dataset = None
            errors = [str(exc)]
        repo_path = resolve_path(repo_override, Path.cwd()) or repository(settings)
        if dataset is not None:
            loader = SourceLoader(repo_path)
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
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("questions validate", "succeeded" if not errors else "failed", data=data))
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
        identifiers: str,
        strict: bool,
    ) -> None:
        settings = merged(ctx.obj, plain_flag=plain_flag, yes_flag=yes_flag, no_input_flag=no_input_flag)
        repo_path = resolve_path(repo_override, Path.cwd()) or repository(settings)
        try:
            dataset = QueryDataset.load(path)
        except Exception as exc:
            raise cli_error(str(exc), code="validation_error", exit_code=2) from exc

        loader = SourceLoader(repo_path)
        leaks: list[int] = []
        if identifiers == "auto":
            for index, query in enumerate(dataset.queries):
                try:
                    source = loader.load(query.target.file)
                    lines = source.text.splitlines()[query.target.start_line - 1 : query.target.end_line]
                    source_identifiers = {
                        token
                        for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", "\n".join(lines))
                        if token.lower() not in _RUST_KEYWORDS
                    }
                except (OSError, ValueError):
                    source_identifiers = set()
                if any(
                    re.search(rf"(?<![A-Za-z0-9_]){re.escape(identifier)}(?![A-Za-z0-9_])", query.text)
                    for identifier in source_identifiers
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
        if fmt(settings, format_value, json_flag) == "json":
            emit_json(envelope("questions audit", "succeeded", data=data))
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
