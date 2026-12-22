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

from .memory_probe import measure_isolated
from .publish import normalize_view, publish_view, read_view
from .relate_session import connect
from .view import GraphView
from .workspace import WorkspaceFactory


def _written_count(rows: tuple[dict[str, Any], ...]) -> int:
    """Extract the count shape used by Reflex's bounded write statements."""
    total = 0
    for row in rows:
        value = row.get("n", row.get("written", 0))
        if isinstance(value, int):
            total += value
    return total


def _unmatched_callshape_rows(
    snapshot: GraphView, rows: Any
) -> list[dict[str, Any]]:
    """Input rows for which callshape's MATCH found no target edge."""
    functions = {}
    for key, node in snapshot.nodes().items():
        if "Function" in node.labels:
            functions[(node.props.get("path"), int(node.props.get("line_number") or 0))] = key
    unmatched = []
    for row in rows or ():
        caller = functions.get((row.get("path"), int(row.get("caller_line") or 0)))
        matched = False
        if caller is not None:
            for edge in snapshot.edges().values():
                if edge.start != caller or edge.type not in {"CALLS", "CALLS_EXTERNAL"}:
                    continue
                if (
                    int(edge.props.get("line_number") or 0) == int(row.get("call_line") or 0)
                    and int(edge.props.get("call_col") or 0) == int(row.get("call_col") or 0)
                ):
                    matched = True
                    break
        if not matched:
            unmatched.append(dict(row))
    return unmatched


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
        memory = measure_isolated(
            {
                "operation": "write",
                "engine": engine,
                "view": view,
                "query": query,
                "params": dict(params),
            }
        )
        unmatched_rows: list[dict[str, Any]] = []
        if diagnostic is None and segment == "callshape" and engine in snapshots:
            unmatched_rows = _unmatched_callshape_rows(
                snapshots[engine], params.get("rows", [])
            )
        executions[engine] = {
            "diagnostic": diagnostic,
            **memory,
            "open_seconds": open_seconds,
            "seed_seconds": seed_seconds,
            "execute_seconds": execute_seconds,
            "snapshot_seconds": snapshot_seconds,
            "publish_seconds": 0.0,
            "written_count": written_count,
            "publish_path": None,
            "publish_error": None,
            "unmatched_input_rows": unmatched_rows,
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
        staging_paths: dict[str, Path] = {}
        final_paths: dict[str, Path] = {}
        for engine in engines:
            target = directory / f"{segment}-{engine}.rl"
            staging = directory / f".{segment}-{engine}.staging.rl"
            final_paths[engine] = target
            started = time.perf_counter()
            try:
                publish_view(successful[engine], staging)
                with connect(staging) as db:
                    published_views[engine] = read_view(db)
                staging_paths[engine] = staging
            except Exception as exc:
                executions[engine]["publish_error"] = f"{type(exc).__name__}: {exc}"
            executions[engine]["publish_seconds"] = time.perf_counter() - started

        publication_errors = [
            engine for engine in engines if executions[engine]["publish_error"] is not None
        ]
        if publication_errors:
            prevention_reason = "publication error in " + ", ".join(publication_errors)
            verified = False
        else:
            normalized_published = [normalize_view(published_views[engine]) for engine in engines]
            published_equal = all(
                item == normalized_published[0] for item in normalized_published
            ) and all(
                normalize_view(published_views[engine]) == normalize_view(successful[engine])
                for engine in engines
            )
            if published_equal:
                for engine in engines:
                    staging_paths[engine].replace(final_paths[engine])
                    executions[engine]["publish_path"] = final_paths[engine].as_posix()
                published = True
            else:
                prevention_reason = "published snapshots differ"
                verified = False
        for staging in staging_paths.values():
            if staging.exists():
                staging.unlink()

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
