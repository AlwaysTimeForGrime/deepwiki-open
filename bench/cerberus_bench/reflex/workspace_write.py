"""Bounded write-segment evaluation across Cypher workspaces.

A write segment is evaluated in fresh invocation-local workspaces, verified as
a detached ``GraphView``, and only then published through the existing Relate
writer.  A workspace error or an engine-output mismatch prevents publication;
there is no partial or unverified fallback path.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from .adapters.relate.driver import RelateDriver
from .memory_probe import measure_isolated
from .publish import normalize_view, publish_view, read_view
from .app.pipeline.working_graph import GraphView
from .workspace import WorkspaceFactory


def _written_count(rows: Sequence[Mapping[str, object]]) -> int:
    """Extract the count shape used by Reflex's bounded write statements."""
    total = 0
    for row in rows:
        value = row.get("n", row.get("written", 0))
        if isinstance(value, int):
            total += value
    return total


def _unmatched_callshape_rows(
    snapshot: GraphView, rows: Iterable[Mapping[str, object]] | None
) -> list[dict[str, object]]:
    """Input rows for which callshape's MATCH found no target edge."""
    nodes, edges = snapshot.materialize()
    sites = set()
    for edge in edges.values():
        caller = nodes[edge.start]
        if "Function" not in caller.labels or edge.type not in {"CALLS", "CALLS_EXTERNAL"}:
            continue
        location = (
            caller.props.get("path"), caller.props.get("line_number"),
            edge.props.get("line_number"), edge.props.get("call_col"),
        )
        if isinstance(location[0], str) and all(type(value) in (int, float) for value in location[1:]):
            sites.add(location)
    return [
        dict(row) for row in rows or ()
        if not isinstance(row.get("path"), str)
        or any(type(row.get(key)) not in (int, float) for key in ("caller_line", "call_line", "call_col"))
        or (row["path"], row["caller_line"], row["call_line"], row["call_col"]) not in sites
    ]


def _publish_verified_run(
    snapshots: Mapping[str, GraphView], executions: dict[str, dict[str, Any]],
    directory: Path, segment: str,
) -> tuple[bool, str | None]:
    """Validate staged files and expose the entire result in one directory rename."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".reflex-write-", dir=directory) as temporary:
            staged = Path(temporary) / "snapshots"
            staged.mkdir()
            names = {engine: f"{segment}-{engine}.rl" for engine in snapshots}
            for engine, view in snapshots.items():
                started = time.perf_counter()
                try:
                    target = staged / names[engine]
                    publish_view(view, target)
                    with RelateDriver.connect(target) as db:
                        recovered = read_view(db)
                    if normalize_view(recovered) != normalize_view(view):
                        return False, "published snapshots differ"
                except Exception as exc:
                    executions[engine]["publish_error"] = f"{type(exc).__name__}: {exc}"
                    return False, f"publication error in {engine}"
                finally:
                    executions[engine]["publish_seconds"] = time.perf_counter() - started

            target = directory / f"{segment}-{uuid4().hex}"
            started = time.perf_counter()
            staged.rename(target)
            finalize_seconds = time.perf_counter() - started
            for engine, name in names.items():
                executions[engine]["publish_seconds"] += finalize_seconds
                executions[engine]["publish_path"] = (target / name).as_posix()
    except OSError as exc:
        for engine in snapshots:
            executions[engine]["publish_error"] = f"{type(exc).__name__}: {exc}"
        return False, "publication finalization failed"
    return True, None


def evaluate_write_segment(
    view: GraphView,
    segment: str,
    query: str,
    params: Mapping[str, Any],
    *,
    engines: tuple[str, ...] = ("relate", "ocg"),
    directory: Path | None = None,
    factory: WorkspaceFactory | None = None,
) -> dict[str, Any]:
    """Execute one bounded write in fresh workspaces and publish if verified.

    The per-engine end-to-end timing includes workspace creation and seeding
    (import), Cypher execution, snapshot recovery (export), and publication
    through Relate when the cross-engine verification succeeds.
    Published files share a unique run subdirectory of ``directory``.
    ``factory`` selects the workspace factory for the in-process
    workspaces; isolated memory-probe children select their own factory
    through the child composition root.
    """
    if factory is None:
        factory = WorkspaceFactory()
    if directory is not None and (
        segment in {"", ".", ".."} or any(separator in segment for separator in ("/", "\\", ":"))
    ):
        raise ValueError("segment must be a single output name")
    evaluation_started = time.perf_counter()
    executions: dict[str, dict[str, Any]] = {}
    snapshots: dict[str, GraphView] = {}

    for engine in engines:
        open_started = time.perf_counter()
        workspace = factory.open(engine)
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
            },
        )
        unmatched_rows: list[dict[str, object]] = []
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
    if successful and len(successful) == len(engines):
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
        published_equal, prevention_reason = _publish_verified_run(successful, executions, directory, segment)
        published = verified = prevention_reason is None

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


__all__ = ["evaluate_write_segment"]
