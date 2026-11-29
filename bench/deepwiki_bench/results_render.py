"""Deterministic Markdown rendering for published result records."""

from __future__ import annotations

from collections.abc import Sequence

from .results_models import LevelMeta, RunRecord


def render_agents(
    *,
    level: str,
    meta: LevelMeta,
    children: Sequence[tuple[str, str]],
    run: RunRecord | None = None,
) -> str:
    """Prose router for AGENTS.md. STRICTLY NO TABLES, METRICS, OR ARTIFACT PATHS."""
    out: list[str] = [f"# {meta.title}", ""]
    if meta.description:
        out.extend((meta.description, ""))
    if meta.question:
        out.extend((f"Research question: {meta.question}", ""))
    if meta.hypothesis:
        out.extend((f"Hypothesis: {meta.hypothesis}", ""))
    if meta.notes:
        out.extend((meta.notes, ""))

    if run and run.notes:
        out.extend((f"Run notes: {run.notes}", ""))

    if children:
        out.append(f"{level.capitalize()} navigation:")
        for name, link in sorted(children):
            out.append(f"- [{name}]({link})")
        out.append("")

    out.append("Current structured catalog: [INDEX.md](INDEX.md).")
    return "\n".join(out).strip() + "\n"


def render_index(
    *,
    level: str,
    meta: LevelMeta,
    runs: Sequence[RunRecord],
    sub_levels: Sequence[tuple[str, str, int, str]],
) -> str:
    """Structured catalog for INDEX.md. Owns tables, metrics, and latest run summaries."""
    out: list[str] = [f"# {meta.title} — Catalog", ""]
    if meta.description:
        out.extend((meta.description, ""))

    if level != "run" and sub_levels:
        out.extend(
            [
                f"| {level.capitalize()} | Title | Runs | Latest Run |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for name, title, count, latest in sorted(sub_levels):
            out.append(f"| [{name}]({name}/INDEX.md) | {title} | {count} | {latest} |")
        out.append("")

    if runs:
        out.extend(
            [
                "### Runs",
                "",
                "| Run ID | Created | Headline Metric | Value | Cost (USD) | Status |",
                "| :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for run in sorted(runs, key=lambda item: item.created_at, reverse=True):
            cost_str = f"${run.usage.get('cost_usd', 0.0):.5f}"
            metric = run.headline.metric if run.headline else "—"
            value = f"{run.headline.value:.4f}" if run.headline else "—"
            out.append(
                f"| [{run.run_id}](runs/{run.run_id}/INDEX.md) | "
                f"{run.created_at.strftime('%Y-%m-%d %H:%M')} | {metric} | "
                f"{value} | {cost_str} | Completed |"
            )
        out.append("")

    out.append("Navigation router: [AGENTS.md](AGENTS.md).")
    return "\n".join(out).strip() + "\n"


def render_run_index(run: RunRecord) -> str:
    """Render run-level INDEX.md."""
    cost_str = f"${run.usage.get('cost_usd', 0.0):.5f}"
    out: list[str] = [
        f"# Run: {run.run_id}",
        "",
        f"- **Repository:** {run.repo.name} ({run.repo.revision or 'untracked'})",
        f"- **Campaign:** {run.campaign}",
        f"- **Experiment:** {run.experiment}",
        f"- **Variant:** {run.variant}",
        f"- **Created At:** {run.created_at.isoformat()}",
        (
            f"- **Headline:** `{run.headline.metric}` = `{run.headline.value:.4f}`"
            if run.headline
            else "- **Headline:** not available"
        ),
        f"- **Cost:** {cost_str}",
        "",
        "### Node Results",
        "",
        "| Node ID | Kind | Metrics |",
        "| :--- | :--- | :--- |",
    ]
    for node in run.nodes:
        metrics_str = ", ".join(f"{key}: {value:.4f}" for key, value in node.metrics.items())
        out.append(f"| {node.node_id} | {node.kind} | {metrics_str} |")
    out.extend(("", "### Artifacts", f"- Retention Mode: `{run.artifacts.retention_mode}`"))
    if run.artifacts.artifact_uri:
        out.append(f"- URI: `{run.artifacts.artifact_uri}`")
    out.extend(("", "Navigation router: [AGENTS.md](AGENTS.md)."))
    return "\n".join(out).strip() + "\n"
