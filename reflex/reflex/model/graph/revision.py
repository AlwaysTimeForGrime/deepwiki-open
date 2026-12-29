"""Graph revision and materialized slice value types."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .records import Edge, EdgeKey, Node, NodeKey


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


@runtime_checkable
class _MaterializableGraph(Protocol):
    def materialize(self) -> tuple[Mapping[NodeKey, Node], Mapping[EdgeKey, Edge]]: ...


@runtime_checkable
class _CallableRecords(Protocol):
    def nodes(self) -> Mapping[NodeKey, Node]: ...

    def edges(self) -> Mapping[EdgeKey, Edge]: ...


@runtime_checkable
class _AttributeRecords(Protocol):
    @property
    def nodes(self) -> Mapping[NodeKey, Node]: ...

    @property
    def edges(self) -> Mapping[EdgeKey, Edge]: ...


type GraphRecordsSource = (
    _MaterializableGraph | _CallableRecords | _AttributeRecords
)
type _GraphRecordsSource = GraphRecordsSource


def _graph_records(
    graph: GraphRecordsSource,
) -> tuple[Mapping[NodeKey, Node], Mapping[EdgeKey, Edge]]:
    if isinstance(graph, _MaterializableGraph):
        return graph.materialize()
    # ``nodes``/``edges`` arrive either as bound methods (graph readers) or
    # as plain mappings (GraphSlice/GraphSnapshot records); the union cannot
    # express callable-vs-value, so this stays a deliberately small shim.
    nodes_attr = getattr(graph, "nodes")
    edges_attr = getattr(graph, "edges")
    nodes = nodes_attr() if callable(nodes_attr) else nodes_attr
    edges = edges_attr() if callable(edges_attr) else edges_attr
    return nodes, edges


def revision_from_nodes(nodes: Mapping[NodeKey, Node]) -> GraphRevision | None:
    """Extract the single stamped base revision from materialized nodes."""
    revisions = [
        node.props
        for node in nodes.values()
        if "ReflexRevision" in node.labels
    ]
    if len(revisions) != 1:
        return None
    props = revisions[0]
    return GraphRevision(
        revision=str(props["revision"]),
        root=str(props.get("root") or ""),
        source_fingerprint=str(props.get("source_fingerprint") or ""),
        runtime_status=str(props.get("runtime_status") or "pending"),
    )
