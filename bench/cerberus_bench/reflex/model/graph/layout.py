"""Fingerprint and validate coordinates stored in a logical graph snapshot."""

import hashlib
import json
from math import isfinite

from .canonical import _canonical_props
from .records import Node, NodeKey
from .revision import _GraphRecordsSource, _graph_records

LAYOUT_SCHEMA = 1
COORDINATE_PROPS = ("viz_x", "viz_y")
LAYOUT_STAMP = "viz_layout"

type Point = tuple[float, float]


def canonical_layout_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def layout_revision_node(graph: _GraphRecordsSource) -> tuple[NodeKey, Node]:
    nodes, _ = _graph_records(graph)
    revisions = [(key, node) for key, node in nodes.items() if "ReflexRevision" in node.labels]
    if len(revisions) != 1:
        raise ValueError("layout requires a snapshot with one ReflexRevision node")
    return revisions[0]


def layout_input_fingerprint(graph: _GraphRecordsSource) -> str:
    """Hash the whole logical graph, excluding only layout-owned node fields."""
    nodes, edges = _graph_records(graph)
    node_rows = [
        (
            key,
            sorted(node.labels),
            _canonical_props({
                name: value for name, value in node.props.items()
                if name not in COORDINATE_PROPS
                and (name != LAYOUT_STAMP or "ReflexRevision" not in node.labels)
            }),
        )
        for key, node in nodes.items()
    ]
    edge_rows = [
        (edge.start, edge.end, edge.type, _canonical_props(edge.props))
        for edge in edges.values()
    ]
    payload = canonical_layout_json({
        "nodes": sorted(node_rows, key=canonical_layout_json),
        "edges": sorted(edge_rows, key=canonical_layout_json),
    })
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def stored_layout(graph: _GraphRecordsSource) -> dict[NodeKey, Point]:
    """Find and validate the layout before any exporter writes data."""
    _, revision = layout_revision_node(graph)
    stamp = revision.props.get(LAYOUT_STAMP)
    if not isinstance(stamp, str):
        raise ValueError("missing layout stamp; regenerate with reflex.layout")
    try:
        metadata: object = json.loads(stamp)
    except ValueError as error:
        raise ValueError("invalid layout stamp; regenerate with reflex.layout") from error
    if not isinstance(metadata, dict):
        raise ValueError("invalid layout stamp; regenerate with reflex.layout")
    schema = metadata.get("schema_version")
    if type(schema) is not int or schema != LAYOUT_SCHEMA:
        raise ValueError("unsupported layout stamp; regenerate with reflex.layout")
    if metadata.get("input_fingerprint") != layout_input_fingerprint(graph):
        raise ValueError("stale layout; regenerate with reflex.layout")

    nodes, _ = _graph_records(graph)
    points = {}
    for key, node in nodes.items():
        x, y = (node.props.get(prop) for prop in COORDINATE_PROPS)
        if not isinstance(x, float) or not isinstance(y, float) or not (isfinite(x) and isfinite(y)):
            raise ValueError(f"invalid layout coordinates for {key!r}; regenerate with reflex.layout")
        points[key] = (x, y)
    return points


__all__ = ["layout_input_fingerprint", "stored_layout"]
