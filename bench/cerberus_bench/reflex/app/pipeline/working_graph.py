"""In-process working graph for the Reflex pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Iterable, Literal, Mapping

from ...model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    Op,
    RemoveProp,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from ...model.graph.records import Edge, EdgeKey, Node, NodeKey
from ...model.graph.revision import GraphRevision, GraphSlice, revision_from_nodes
from ...model.graph.traversal import (
    incoming as _incoming,
    neighbors as _neighbors,
    outgoing as _outgoing,
    subgraph as _subgraph,
)
from ...ports.graph.reader import GraphReader


@dataclass
class _Store:
    nodes: dict[NodeKey, Node] = field(default_factory=dict)
    edges: dict[EdgeKey, Edge] = field(default_factory=dict)


class GraphView(GraphReader):
    """Base store plus an ordered op log.

    Reads resolve ops over the base store; ``materialize`` folds everything
    into concrete dicts. ``apply`` returns a new view — cheap, since the base
    store is shared and only the op tuple grows. ``apply``, ``fork``, and
    ``ops_since`` are internal build mechanics for the runner.
    """

    __slots__ = ("_base", "_ops", "_mat", "meta")

    def __init__(
        self,
        base: _Store | None = None,
        ops: tuple[Op, ...] = (),
        meta: Mapping[str, Any] | None = None,
    ) -> None:
        self._base: _Store = base if base is not None else _Store()
        self._ops: tuple[Op, ...] = ops
        self._mat: tuple[dict[NodeKey, Node], dict[EdgeKey, Edge]] | None = None
        self.meta: dict[str, object] = dict(meta or {})

    @classmethod
    def empty(cls) -> "GraphView":
        return cls()

    @classmethod
    def from_records(
        cls, nodes: Mapping[NodeKey, Node], edges: Mapping[EdgeKey, Edge]
    ) -> "GraphView":
        """Take a snapshot of an invocation-local Cypher workspace."""
        return cls(_Store(dict(nodes), dict(edges)))

    @classmethod
    def from_reader(cls, reader: GraphReader) -> "GraphView":
        """Make an application-owned working copy from a stable reader."""
        if isinstance(reader, cls):
            return reader
        return cls.from_records(dict(reader.nodes()), dict(reader.edges()))

    # -- mutation (internal build mechanics) ------------------------------

    def apply(self, *ops: Op) -> "GraphView":
        """Return a new view with ``ops`` appended to the log."""
        return GraphView(self._base, self._ops + tuple(ops), self.meta)

    # -- GraphReader --------------------------------------------------------

    def base_revision(self) -> GraphRevision | None:
        return revision_from_nodes(self.nodes())

    def materialize(self) -> tuple[dict[NodeKey, Node], dict[EdgeKey, Edge]]:
        """Fold the op log into concrete node/edge dicts."""
        if self._mat is not None:
            return self._mat
        nodes: dict[NodeKey, Node] = dict(self._base.nodes)
        edges: dict[EdgeKey, Edge] = dict(self._base.edges)
        for op in self._ops:
            if isinstance(op, SetProp):
                node = nodes.get(op.node)
                if node is not None:
                    nodes[op.node] = Node(
                        node.labels,
                        MappingProxyType({**node.props, op.prop: op.value}),
                    )
            elif isinstance(op, RemoveProp):
                node = nodes.get(op.node)
                if node is not None and op.prop in node.props:
                    props = dict(node.props)
                    del props[op.prop]
                    nodes[op.node] = Node(node.labels, MappingProxyType(props))
            elif isinstance(op, UpsertNode):
                existing = nodes.get(op.key)
                labels = op.labels | (existing.labels if existing else frozenset())
                props: dict[str, Any] = dict(existing.props) if existing else {}
                props.update(op.props)
                nodes[op.key] = Node(labels, MappingProxyType(props))
            elif isinstance(op, UpsertEdge):
                existing_edge = edges.get(op.key)
                props = dict(existing_edge.props) if existing_edge else {}
                props.update(op.props)
                edges[op.key] = Edge(
                    op.type, op.start, op.end, MappingProxyType(props)
                )
            elif isinstance(op, DeleteNode):
                nodes.pop(op.key, None)
                for ekey in [
                    ekey
                    for ekey, edge in edges.items()
                    if edge.start == op.key or edge.end == op.key
                ]:
                    del edges[ekey]
            elif isinstance(op, DeleteEdges):
                for key in [
                    k
                    for k, e in edges.items()
                    if e.type == op.edge_type
                    and all(e.props.get(p) == v for p, v in op.props.items())
                    and (op.start_in is None or e.start in op.start_in)
                    and (op.end_in is None or e.end in op.end_in)
                ]:
                    del edges[key]
        self._mat = (nodes, edges)
        return self._mat

    def nodes(self) -> dict[NodeKey, Node]:
        return self.materialize()[0]

    def edges(self) -> dict[EdgeKey, Edge]:
        return self.materialize()[1]

    def node(self, key: NodeKey) -> Node | None:
        return self.nodes().get(key)

    def edge(self, key: EdgeKey) -> Edge | None:
        return self.edges().get(key)

    def outgoing(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]:
        return _outgoing(self.edges(), key, types=types)

    def incoming(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]:
        return _incoming(self.edges(), key, types=types)

    def neighbors(
        self,
        key: NodeKey,
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
    ) -> tuple[NodeKey, ...]:
        return _neighbors(self.edges(), key, types=types, direction=direction)

    def subgraph(
        self,
        seeds: Iterable[NodeKey],
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
        depth: int = 1,
    ) -> GraphSlice:
        return _subgraph(
            self.nodes(),
            self.edges(),
            seeds,
            types=types,
            direction=direction,
            depth=depth,
            base_revision=self.base_revision(),
        )

    def ops_since(self, other: "GraphView") -> tuple[Op, ...]:
        """Ops this view added on top of ``other``'s log."""
        if self._base is not other._base or self._ops[: len(other._ops)] != other._ops:
            raise ValueError("views do not share a common base/history")
        return tuple(self._ops[len(other._ops) :])

    def fork(self) -> "GraphView":
        """An independent view sharing this view's base and op history."""
        return GraphView(self._base, self._ops, self.meta)


__all__ = ["GraphView"]
