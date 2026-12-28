"""Bounded write-segment evaluation across Cypher workspace ports."""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict
from uuid import uuid4

from ...model.graph.canonical import normalize_view
from ...model.graph.revision import GraphRecordsSource, _graph_records
from ...model.graph.snapshot import GraphSnapshot
from ...ports.evaluation.workspace import SnapshotArchiver, WorkspaceFactory
from .memory_probe import measure_isolated


class EngineWriteReport(TypedDict):
    """Per-engine metrics and outcome for :func:`evaluate_write_segment`."""

    diagnostic: str | None
    memory_measurement: str
    baseline_peak_rss_bytes: int
    peak_rss_bytes: int
    peak_rss_delta_bytes: int
    memory_probe_error: str | None
    open_seconds: float
    seed_seconds: float
    execute_seconds: float
    snapshot_seconds: float
    publish_seconds: float
    end_to_end_seconds: float
    written_count: int
    publish_path: str | None
    publish_error: str | None
    unmatched_input_rows: list[dict[str, object]]


class WriteSegmentReport(TypedDict):
    """Top-level report returned by :func:`evaluate_write_segment`."""

    segment: str
    verified: bool
    snapshot_equal: bool
    published: bool
    published_equal: bool
    prevention_reason: str | None
    engines: dict[str, EngineWriteReport]
    evaluation_wall_seconds: float


def _written_count(rows: Sequence[Mapping[str, object]]) -> int:
    """Extract the count shape used by Reflex's bounded write statements."""
    total = 0
    for row in rows:
        value = row.get("n", row.get("written", 0))
        if isinstance(value, int):
            total += value
    return total


def _unmatched_callshape_rows(
    snapshot: GraphRecordsSource,
    rows: Iterable[Mapping[str, object]] | None,
) -> list[dict[str, object]]:
    """Input rows for which callshape's MATCH found no target edge."""
    nodes, edges = _graph_records(snapshot)
    sites: set[tuple[object, ...]] = set()
    for edge in edges.values():
        caller = nodes[edge.start]
        if "Function" not in caller.labels or edge.type not in {"CALLS", "CALLS_EXTERNAL"}:
            continue
        location = (
            caller.props.get("path"),
            caller.props.get("line_number"),
            edge.props.get("line_number"),
            edge.props.get("call_col"),
        )
        if isinstance(location[0], str) and all(
            type(value) in (int, float) for value in location[1:]
        ):
            sites.add(location)
    unmatched: list[dict[str, object]] = []
    for row in rows or ():
        if not isinstance(row, Mapping):
            continue
        if (
            not isinstance(row.get("path"), str)
            or any(
                type(row.get(key)) not in (int, float)
                for key in ("caller_line", "call_line", "call_col")
            )
            or (
                row["path"],
                row["caller_line"],
                row["call_line"],
                row["call_col"],
            )
            not in sites
        ):
            unmatched.append(dict(row))
    return unmatched


def _publish_verified_run(
    snapshots: Mapping[str, GraphSnapshot],
    executions: dict[str, EngineWriteReport],
    directory: Path,
    segment: str,
    archiver: SnapshotArchiver,
) -> tuple[bool, str | None]:
    """Validate staged files and expose the entire result in one directory rename."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".reflex-write-", dir=directory) as temporary:
            staged = Path(temporary) / "snapshots"
            staged.mkdir()
            names = {engine: f"{segment}-{engine}.rl" for engine in snapshots}
            for engine, snapshot in snapshots.items():
                started = time.perf_counter()
                try:
                    target = staged / names[engine]
                    recovered = archiver.publish_and_read(snapshot, target)
                    if normalize_view(recovered) != normalize_view(snapshot):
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
    view: GraphRecordsSource,
    segment: str,
    query: str,
    params: Mapping[str, object],
    *,
    engines: tuple[str, ...] = ("relate", "ocg"),
    directory: Path | None = None,
    factory: WorkspaceFactory,
    archiver: SnapshotArchiver | None = None,
) -> WriteSegmentReport:
    """Execute one bounded write in fresh workspaces and publish if verified."""
    if directory is not None and (
        segment in {"", ".", ".."}
        or any(separator in segment for separator in ("/", "\\", ":"))
    ):
        raise ValueError("segment must be a single output name")
    if directory is not None and archiver is None:
        raise ValueError("archiver is required when directory is specified")
    evaluation_started = time.perf_counter()
    executions: dict[str, EngineWriteReport] = {}
    snapshots: dict[str, GraphSnapshot] = {}

    for engine in engines:
        open_started = time.perf_counter()
        workspace = factory.open(engine)
        open_seconds = time.perf_counter() - open_started
        seed_started = time.perf_counter()
        diagnostic: str | None = None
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
            raw_rows = params.get("rows", [])
            if isinstance(raw_rows, Iterable) and not isinstance(raw_rows, (str, bytes)):
                row_items = [row for row in raw_rows if isinstance(row, Mapping)]
                unmatched_rows = _unmatched_callshape_rows(snapshots[engine], row_items)
        executions[engine] = {
            "diagnostic": diagnostic,
            "memory_measurement": memory["memory_measurement"],
            "baseline_peak_rss_bytes": memory["baseline_peak_rss_bytes"],
            "peak_rss_bytes": memory["peak_rss_bytes"],
            "peak_rss_delta_bytes": memory["peak_rss_delta_bytes"],
            "memory_probe_error": memory["memory_probe_error"],
            "open_seconds": open_seconds,
            "seed_seconds": seed_seconds,
            "execute_seconds": execute_seconds,
            "snapshot_seconds": snapshot_seconds,
            "publish_seconds": 0.0,
            "end_to_end_seconds": 0.0,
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
    prevention_reason: str | None = None
    if failed:
        prevention_reason = "workspace error in " + ", ".join(failed)
    elif not snapshot_equal:
        prevention_reason = "engine snapshots differ"

    verified = prevention_reason is None
    published = False
    published_equal = False
    if verified and directory is not None:
        assert archiver is not None
        published_equal, prevention_reason = _publish_verified_run(
            successful, executions, directory, segment, archiver
        )
        published = verified = prevention_reason is None

    engine_reports: dict[str, EngineWriteReport] = {}
    for engine in engines:
        prev = executions[engine]
        end_to_end = (
            prev["open_seconds"]
            + prev["seed_seconds"]
            + prev["execute_seconds"]
            + prev["snapshot_seconds"]
            + prev["publish_seconds"]
        )
        engine_reports[engine] = {
            "diagnostic": prev["diagnostic"],
            "memory_measurement": prev["memory_measurement"],
            "baseline_peak_rss_bytes": prev["baseline_peak_rss_bytes"],
            "peak_rss_bytes": prev["peak_rss_bytes"],
            "peak_rss_delta_bytes": prev["peak_rss_delta_bytes"],
            "memory_probe_error": prev["memory_probe_error"],
            "open_seconds": prev["open_seconds"],
            "seed_seconds": prev["seed_seconds"],
            "execute_seconds": prev["execute_seconds"],
            "snapshot_seconds": prev["snapshot_seconds"],
            "publish_seconds": prev["publish_seconds"],
            "end_to_end_seconds": end_to_end,
            "written_count": prev["written_count"],
            "publish_path": prev["publish_path"],
            "publish_error": prev["publish_error"],
            "unmatched_input_rows": prev["unmatched_input_rows"],
        }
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


__all__ = ["EngineWriteReport", "WriteSegmentReport", "evaluate_write_segment"]
