"""Rich renderers for the Click CLI. No core runner imports this."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from rich.box import ASCII, ROUNDED
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


def console(*, plain: bool = False) -> Console:
    return Console(
        no_color=plain,
        force_terminal=False if plain else None,
        highlight=False,
        soft_wrap=True,
        width=180 if plain else None,
    )


def error_console(*, plain: bool = False) -> Console:
    return Console(
        stderr=True,
        no_color=plain,
        force_terminal=False if plain else None,
        highlight=False,
        soft_wrap=True,
        width=180 if plain else None,
    )


def _box(plain: bool):
    return ASCII if plain else ROUNDED


def banner(*, plain: bool = False) -> Panel:
    text = Text()
    text.append("DeepWiki Bench", style="bold cyan")
    text.append("\nmeasure what retrieval actually finds", style="dim")
    return Panel(text, box=_box(plain), border_style="cyan", expand=False)


def header(
    *,
    repository: str,
    revision: str | None,
    files: int,
    chunks: int,
    queries: int,
    provider: str,
    model: str,
    plain: bool,
) -> None:
    body = Text()
    body.append("retrieval", style="bold")
    body.append(f" | {Path(repository).name}")
    if revision:
        body.append(f" @ {revision[:8]}", style="dim")
    body.append("\n")
    body.append(f"{files} files | {chunks:,} chunks | {queries} queries\n", style="dim")
    body.append(f"{provider}/{model}", style="cyan")
    error_console(plain=plain).print(Panel(body, box=_box(plain), border_style="cyan", expand=False))


def cost_panel(
    *,
    provider: str,
    model: str,
    files: int,
    chunks: int,
    queries: int,
    requests: int,
    tokens: int,
    cost: float,
    upper: float,
    max_cost: float | None,
    plain: bool,
) -> None:
    body = Text()
    body.append(f"Live request | {provider}/{model}\n", style="bold")
    body.append(f"{files} files | {chunks:,} chunks | {queries} queries\n", style="dim")
    body.append(f"{requests} requests | ~{tokens:,} input tokens\n", style="dim")
    body.append(f"est. ${cost:.4f} (upper ${upper:.4f})", style="cyan")
    if max_cost is not None:
        body.append(f" | ceiling ${max_cost:.2f}", style="dim")
    error_console(plain=plain).print(Panel(body, title="cost preflight", box=_box(plain), border_style="yellow", expand=False))


def results(
    *,
    metrics: Mapping[str, float],
    intervals: Mapping[str, Sequence[float]],
    baseline: Mapping[str, float],
    explain: bool,
    plain: bool,
) -> None:
    order = _metric_order(metrics)
    table = Table(box=_box(plain), border_style="cyan", header_style="bold cyan")
    table.add_column("metric")
    table.add_column("value", justify="right")
    table.add_column("95% CI", justify="right")
    if baseline:
        table.add_column("vs baseline", justify="right")

    for name in order:
        value = metrics[name]
        low, high = intervals.get(name, (0.0, 0.0))
        row = [name, f"{value:.3f}", f"[{low:.3f}, {high:.3f}]"]
        if baseline:
            if name in baseline:
                delta = value - baseline[name]
                style = "green" if delta > 0 else "red" if delta < 0 else "dim"
                row.append(Text(f"{delta:+.3f}", style=style))
            else:
                row.append("-")
        table.add_row(*row)

    console(plain=plain).print(table)
    if explain:
        console(plain=plain).print(
            Panel(
                "recall@k - target span overlaps a top-k chunk\n"
                "first_line_recall@k - target start line is inside a top-k chunk\n"
                "mrr - mean reciprocal rank of the first strict hit",
                title="definitions",
                box=_box(plain),
                border_style="dim",
            )
        )


def artifacts(run_dir: Path, names: Sequence[str], *, plain: bool) -> None:
    body = Text()
    for name in names:
        body.append(f"  {name}\n", style="dim")
    console(plain=plain).print(Panel(body, title=f"run | {run_dir}", box=_box(plain), border_style="green", expand=False))
    console(plain=plain).print(
        Text("Next  deepwiki-bench runs show ", style="dim")
        + Text(str(run_dir), style="cyan")
        + Text("   |   deepwiki-bench report ", style="dim")
        + Text(str(run_dir), style="cyan")
    )


def doctor(checks: Sequence[Mapping[str, Any]], *, plain: bool) -> None:
    table = Table(box=_box(plain), border_style="cyan", header_style="bold cyan")
    table.add_column("check")
    table.add_column("status")
    table.add_column("detail")
    table.add_column("fix")
    for check in checks:
        status = str(check["status"])
        style = {"ok": "green", "warn": "yellow", "fail": "red"}.get(status, "white")
        table.add_row(
            str(check["name"]),
            Text(status, style=style),
            str(check.get("detail", "")),
            str(check.get("fix", "")),
        )
    console(plain=plain).print(table)


def runs_table(rows: Sequence[Mapping[str, Any]], *, plain: bool) -> None:
    table = Table(box=_box(plain), border_style="cyan", header_style="bold cyan")
    for column in ("run", "recipe", "created", "repo", "model", "headline", "status"):
        table.add_column(column, overflow="fold")
    for row in rows:
        table.add_row(
            str(row.get("run_id", "")),
            str(row.get("recipe", "")),
            str(row.get("created_at", ""))[:19],
            str(row.get("repo", "")),
            str(row.get("model", "")),
            str(row.get("headline", "")),
            str(row.get("status", "")),
        )
    console(plain=plain).print(table)


def scan_summary(files: Sequence[Path], *, plain: bool) -> None:
    total_bytes = sum(path.stat().st_size for path in files)
    table = Table(box=_box(plain), border_style="cyan", header_style="bold cyan")
    table.add_column("files", justify="right")
    table.add_column("bytes", justify="right")
    table.add_column("sample")
    sample = "\n".join(str(path) for path in files[:10])
    table.add_row(str(len(files)), f"{total_bytes:,}", sample or "-")
    console(plain=plain).print(table)


def chunks_summary(
    *,
    chunks: int,
    mean_size: float,
    max_size: int,
    sample: Sequence[Mapping[str, Any]],
    plain: bool,
) -> None:
    table = Table(box=_box(plain), border_style="cyan", header_style="bold cyan")
    table.add_column("chunks", justify="right")
    table.add_column("mean", justify="right")
    table.add_column("max", justify="right")
    table.add_row(str(chunks), f"{mean_size:.1f}", str(max_size))
    console(plain=plain).print(table)
    for item in sample:
        console(plain=plain).print(
            Panel(
                Text(str(item.get("text", ""))[:1200]),
                title=f"{item.get('file')}:{item.get('start_line')}-{item.get('end_line')}",
                box=_box(plain),
                border_style="dim",
            )
        )


def questions_summary(
    *,
    valid: bool,
    count: int,
    errors: Sequence[str],
    leaks: Sequence[int] = (),
    duplicates: Sequence[int] = (),
    plain: bool,
) -> None:
    table = Table(box=_box(plain), border_style="cyan", header_style="bold cyan")
    table.add_column("queries", justify="right")
    table.add_column("valid")
    table.add_column("leaks", justify="right")
    table.add_column("duplicates", justify="right")
    table.add_row(str(count), "yes" if valid else "no", str(len(leaks)), str(len(duplicates)))
    console(plain=plain).print(table)
    for error in errors[:20]:
        console(plain=plain).print(Text(f"  x {error}", style="red"))


def metric_order(metrics: Mapping[str, float]) -> list[str]:
    return _metric_order(metrics)


def _metric_order(metrics: Mapping[str, float]) -> list[str]:
    preferred = []
    for k in (1, 5, 10):
        for prefix in ("recall", "first_line_recall", "unit_recall"):
            name = f"{prefix}@{k}"
            if name in metrics:
                preferred.append(name)
    if "mrr" in metrics:
        preferred.append("mrr")
    return preferred + sorted(name for name in metrics if name not in preferred)
