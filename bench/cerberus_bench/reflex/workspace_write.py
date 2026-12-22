"""Bounded write-segment evaluation across Cypher workspaces.

A write segment is evaluated in fresh invocation-local workspaces, verified as
a detached ``GraphView``, and only then published through the existing Relate
writer.  A workspace error or an engine-output mismatch prevents publication;
there is no partial or unverified fallback path.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Mapping

import psutil

from .publish import normalize_view, publish_view, read_view
from .relate_session import connect
from .view import GraphView
from .workspace import WorkspaceFactory


def _rss_bytes() -> int:
    return int(psutil.Process().memory_info().rss)


def _written_count(rows: tuple[dict[str, Any], ...]) -> int:
    """Extract the count shape used by Reflex's bounded write statements."""
    total = 0
    for row in rows:
        value = row.get("n", row.get("written", 0))
        if isinstance(value, int):
            total += value
    return total


def evaluate_write_segment(
    view: GraphView,
    segment: str,
    query: str,
    params: Mapping[str, Any],
    *,
    engines: tuple[str, ...] = ("relate", "ocg"),
    directory: Path | None = None,
) -> dict[str, Any]:
    """Execute one bounded write in fresh workspaces and publish if verified.

    The per-engine end-to-end timing includes workspace creation and seeding
    (import), Cypher execution, snapshot recovery (export), and publication
    through Relate when the cross-engine verification succeeds.
    """
    evaluation_started = time.perf_counter()
    executions: dict[str, dict[str, Any]] = {}
    snapshots: dict[str, GraphView] = {}

    for engine in engines:
        peak = _rss_bytes()
        open_started = time.perf_counter()
        workspace = WorkspaceFactory().open(engine)
        open_seconds = time.perf_counter() - open_started
        seed_started = time.perf_counter()
        diagnostic = None
        try:
            workspace.seed(view)
        except Exception as exc:
            diagnostic = f"seed: {type(exc).__name__}: {exc}"
        seed_seconds = time.perf_counter() - seed_started
        peak = max(peak, _rss_bytes())

        execute_seconds = 0.0
        snapshot_seconds = 0.0
        written_count = 0
        if diagnostic is None:
            outcome = workspace.execute(query, params, access="write")
            execute_seconds = outcome.elapsed_seconds
            if outcome.diagnostic is not None:
                diagnostic = outcome.diagnostic.message
            else:
                written_count = _written_count(outcome.rows)
                snapshot_started = time.perf_counter()
                try:
                    snapshots[engine] = workspace.snapshot()
                except Exception as exc:
                    diagnostic = f"snapshot: {type(exc).__name__}: {exc}"
                snapshot_seconds = time.perf_counter() - snapshot_started
        workspace.close()
        peak = max(peak, _rss_bytes())
        executions[engine] = {
            "diagnostic": diagnostic,
            "open_seconds": open_seconds,
            "seed_seconds": seed_seconds,
            "execute_seconds": execute_seconds,
            "snapshot_seconds": snapshot_seconds,
            "publish_seconds": 0.0,
            "written_count": written_count,
            "publish_path": None,
            "publish_error": None,
            "peak_rss_bytes": peak,
        }

    successful = {
        engine: snapshots[engine]
        for engine in engines
        if executions[engine]["diagnostic"] is None and engine in snapshots
    }
    snapshot_equal = False
    if len(successful) == len(engines):
        normalized = [normalize_view(successful[engine]) for engine in engines]
        snapshot_equal = all(item == normalized[0] for item in normalized)

    failed = [engine for engine in engines if executions[engine]["diagnostic"] is not None]
    prevention_reason = None
    if failed:
        prevention_reason = "workspace error in " + ", ".join(failed)
    elif not snapshot_equal:
        prevention_reason = "engine snapshots differ"

    verified = prevention_reason is None
    published = False
    published_equal = False
    if verified and directory is not None:
        directory.mkdir(parents=True, exist_ok=True)
        published_views = {}
        for engine in engines:
            target = directory / f"{segment}-{engine}.rl"
            started = time.perf_counter()
            try:
                publish_view(successful[engine], target)
                with connect(target) as db:
                    published_views[engine] = read_view(db)
                executions[engine]["publish_path"] = target.as_posix()
            except Exception as exc:
                executions[engine]["publish_error"] = f"{type(exc).__name__}: {exc}"
            executions[engine]["publish_seconds"] = time.perf_counter() - started
            executions[engine]["peak_rss_bytes"] = max(
                executions[engine]["peak_rss_bytes"], _rss_bytes()
            )
        published = all(
            executions[engine]["publish_error"] is None
            and executions[engine]["publish_path"] is not None
            for engine in engines
        )
        if published:
            normalized_published = [normalize_view(published_views[engine]) for engine in engines]
            published_equal = all(
                item == normalized_published[0] for item in normalized_published
            ) and all(
                normalize_view(published_views[engine]) == normalize_view(successful[engine])
                for engine in engines
            )

    engine_reports = {}
    for engine in engines:
        report = dict(executions[engine])
        report["end_to_end_seconds"] = (
            report["open_seconds"]
            + report["seed_seconds"]
            + report["execute_seconds"]
            + report["snapshot_seconds"]
            + report["publish_seconds"]
        )
        engine_reports[engine] = report
    return {
        "segment": segment,
        "verified": verified,
        "snapshot_equal": snapshot_equal,
        "published": published,
        "published_equal": published_equal,
        "prevention_reason": prevention_reason,
        "engines": engine_reports,
        "evaluation_wall_seconds": time.perf_counter() - evaluation_started,
    }
