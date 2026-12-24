"""Shared helpers for graph-native stages."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cerberus_bench.reflex.model.graph.changes import Op
from cerberus_bench.reflex.model.graph.records import (
    EdgeKey,
    Node,
    NodeKey,
    prop_int,
)
from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol

PARAMS_PROPS = (
    "params",
    "arity",
    "n_defaults",
    "kwonly",
    "kwonly_required",
    "vararg",
    "varkw",
    "posonly",
    "sig_spec",
)


def label_nodes_by_path_line(
    graph: GraphReadProtocol, label: str, prefix: str
) -> dict[tuple[str, int], list[tuple[NodeKey, Node]]]:
    """Nodes carrying ``label`` under ``prefix`` grouped by (path, line)."""
    out: dict[tuple[str, int], list[tuple[NodeKey, Node]]] = {}
    for key, node in graph.nodes().items():
        if label not in node.labels:
            continue
        path = str(node.props.get("path") or "")
        if not path.startswith(prefix):
            continue
        out.setdefault(
            (path, prop_int(node, "line_number")), []
        ).append((key, node))
    return out


def funcs_by_path_line(
    graph: GraphReadProtocol, prefix: str
) -> dict[tuple[str, int], list[tuple[NodeKey, Node]]]:
    """Function nodes under ``prefix`` grouped by ``(path, line_number)``."""
    return label_nodes_by_path_line(graph, "Function", prefix)


def function_rows(graph: GraphReadProtocol, project: Path) -> list[dict[str, Any]]:
    """Function nodes under ``project`` in (path, line) order."""
    prefix = project.as_posix().rstrip("/") + "/"
    rows = [
        {
            "path": str(node.props.get("path") or ""),
            "line": prop_int(node, "line_number"),
            "name": str(node.props.get("name") or ""),
        }
        for node in graph.nodes().values()
        if "Function" in node.labels
        and str(node.props.get("path") or "").startswith(prefix)
    ]
    def _row_key(row: dict[str, Any]) -> tuple[str, int]:
        return (row["path"], row["line"])

    rows.sort(key=_row_key)
    return rows


def calls_external_key(
    start: NodeKey, end: NodeKey, line: int, col: int | None, source: str
) -> EdgeKey:
    return ("CALLS_EXTERNAL", start, end, line, col, source)


def references_key(
    start: NodeKey, end: NodeKey, line: int, col: int | None
) -> EdgeKey:
    return ("REFERENCES", start, end, line, col)


def references_external_key(
    start: NodeKey, end: NodeKey, line: int, col: int | None
) -> EdgeKey:
    return ("REFERENCES_EXTERNAL", start, end, line, col)
