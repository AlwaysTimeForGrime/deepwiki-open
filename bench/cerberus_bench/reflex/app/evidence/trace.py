"""Bind runtime trace observations to graph identities."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from ...model.graph.changes import DeleteEdges, Op, SetProp, UpsertEdge
from ...model.graph.records import NodeKey
from ...ports.graph.reader import GraphReader
from .binding import evidence_record, require_revision, working_copy
from .validate import validate_trace_artifact

#: How far a decorator block may push ``co_firstlineno`` above the ``def`` line.
LINE_TOLERANCE = 15


def apply_trace(view: GraphReader, artifact: Mapping[str, Any]) -> Any:
    """Apply one trace artifact to a working copy bound to its base revision.

    Each artifact becomes its own ``ReflexEvidence`` node (keyed by a digest
    of the envelope) and its own ``CALLS_RUNTIME`` edge set keyed by that
    evidence ID, so per-run observations from different workloads coexist
    on the same revision. ``ReflexRevision.runtime_status`` is revision-level
    and last-write-wins: it reports the status of the most recently applied
    trace artifact, which for mixed runs (one clean run plus one partial or
    failed run) may differ from any individual run's status. The per-run
    truth lives on each ``ReflexEvidence`` node's ``runtime_status`` and
    ``unresolved_count`` properties.
    """
    working = working_copy(view)
    validate_trace_artifact(artifact)
    revision = require_revision(working, artifact)
    record = evidence_record("runtime", artifact)
    functions: dict[str, list[tuple[NodeKey, Mapping[str, Any]]]] = defaultdict(list)
    for key, node in working.nodes().items():
        if "Function" in node.labels:
            path = node.props.get("path")
            if isinstance(path, str):
                functions[path].append((key, node.props))

    def endpoint(row: Mapping[str, Any], side: str) -> NodeKey | None:
        line = row[f"{side}_line"]
        candidates = [
            (abs(props["line_number"] - line), key)
            for key, props in functions[row[f"{side}_path"]]
            if props["name"] == row[f"{side}_name"]
            and abs(props["line_number"] - line) <= LINE_TOLERANCE
        ]
        candidates.sort()
        if candidates and (
            len(candidates) == 1 or candidates[0][0] < candidates[1][0]
        ):
            return candidates[0][1]
        return None

    identifier = str(record.props["id"])
    ops: list[Op] = [
        record,
        DeleteEdges("CALLS_RUNTIME", {"evidence_id": identifier}),
    ]
    unresolved = 0
    observations: dict[tuple[NodeKey, NodeKey, int, int], int] = defaultdict(int)
    for row in artifact["rows"]:
        start, end = endpoint(row, "caller"), endpoint(row, "callee")
        line, col, hits = row["call_line"], row["call_col"], row["hits"]
        if (
            start is None
            or end is None
            or type(line) is not int
            or type(hits) is not int
            or hits <= 0
        ):
            unresolved += 1
            continue
        observations[(start, end, line, col)] += hits
    for (start, end, line, col), hits in observations.items():
        ops.append(
            UpsertEdge(
                ("CALLS_RUNTIME", start, end, line, col, identifier),
                "CALLS_RUNTIME",
                start,
                end,
                {
                    "line_number": line,
                    **({"call_col": col} if col is not None else {}),
                    "hits": hits,
                    "source": "sys.monitoring",
                    "callee_name": working.nodes()[end].props["name"],
                    "observations": 1,
                    "run_id": identifier,
                    "evidence_id": identifier,
                    "revision": artifact["revision"],
                },
            )
        )
    status = (
        "unresolved"
        if unresolved or artifact.get("exit_code", 0)
        else "observed"
    )
    ops.extend(
        (
            SetProp(record.key, "runtime_status", status),
            SetProp(record.key, "unresolved_count", unresolved),
            SetProp(revision, "runtime_status", status),
        )
    )
    return working.apply(*ops)


__all__ = ["LINE_TOLERANCE", "apply_trace"]
