"""Bind runtime trace observations to graph identities."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping

from ...model.graph.changes import DeleteEdges, Op, SetProp, UpsertEdge
from ...model.graph.records import NodeKey
from ...ports.graph.reader import GraphReader
from ..pipeline.working_graph import GraphView
from .binding import evidence_record, require_revision, working_copy
from .validate import Artifact, validate_trace_artifact

#: How far a decorator block may push ``co_firstlineno`` above the ``def`` line.
LINE_TOLERANCE = 15


def apply_trace(view: GraphReader, artifact: Artifact) -> GraphView:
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
    functions: dict[str, list[tuple[NodeKey, int, str]]] = defaultdict(list)
    for key, node in working.nodes().items():
        if "Function" not in node.labels:
            continue
        path = node.props.get("path")
        line_number = node.props.get("line_number")
        name = node.props.get("name")
        if (
            isinstance(path, str)
            and type(line_number) is int
            and isinstance(name, str)
        ):
            functions[path].append((key, line_number, name))

    def endpoint(row: Mapping[str, object], side: str) -> NodeKey | None:
        line = row[f"{side}_line"]
        name = row[f"{side}_name"]
        path = row[f"{side}_path"]
        if (
            type(line) is not int
            or not isinstance(name, str)
            or not isinstance(path, str)
        ):
            return None
        candidates = [
            (abs(fn_line - line), key)
            for key, fn_line, fn_name in functions[path]
            if fn_name == name and abs(fn_line - line) <= LINE_TOLERANCE
        ]
        candidates.sort()
        if candidates and (
            len(candidates) == 1 or candidates[0][0] < candidates[1][0]
        ):
            return candidates[0][1]
        return None

    identifier = str(record.props["id"])
    artifact_revision = artifact["revision"]
    if not isinstance(artifact_revision, str):
        raise ValueError("invalid evidence artifact: 'revision' must be a string")
    ops: list[Op] = [
        record,
        DeleteEdges("CALLS_RUNTIME", {"evidence_id": identifier}),
    ]
    unresolved = 0
    observations: dict[tuple[NodeKey, NodeKey, int, int | None], int] = defaultdict(int)
    rows = artifact["rows"]
    if not isinstance(rows, list):
        raise ValueError("invalid evidence artifact: 'rows' must be a list")
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("invalid evidence artifact: row must be an object")
        start, end = endpoint(row, "caller"), endpoint(row, "callee")
        line, col, hits = row["call_line"], row["call_col"], row["hits"]
        if (
            start is None
            or end is None
            or type(line) is not int
            or not (col is None or type(col) is int)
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
                    "revision": artifact_revision,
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
