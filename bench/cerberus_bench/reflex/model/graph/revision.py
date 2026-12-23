"""Graph revision and materialized slice value types."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .records import Edge, Node, NodeKey, EdgeKey


@dataclass(frozen=True, slots=True)
class GraphRevision:
    """Base revision stamped into a graph snapshot."""

    revision: str
    root: str
    source_fingerprint: str
    runtime_status: str = "pending"


@dataclass(frozen=True, slots=True)
class GraphSlice:
    """Materialized node/edge records and optional base revision."""

    nodes: Mapping[NodeKey, Node]
    edges: Mapping[EdgeKey, Edge]
    base_revision: GraphRevision | None = None


def revision_from_nodes(nodes: Mapping[NodeKey, Node]) -> GraphRevision | None:
    """Extract the single stamped base revision from materialized nodes."""
    revisions = [
        node.props
        for node in nodes.values()
        if "ReflexRevision" in node.labels
    ]
    if len(revisions) != 1:
        return None
    props: Mapping[str, Any] = revisions[0]
    return GraphRevision(
        revision=str(props["revision"]),
        root=str(props.get("root") or ""),
        source_fingerprint=str(props.get("source_fingerprint") or ""),
        runtime_status=str(props.get("runtime_status") or "pending"),
    )
