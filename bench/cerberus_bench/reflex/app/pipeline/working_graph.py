"""In-process working graph for the Reflex pipeline."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal, assert_never, override

from ...model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    Op,
    RemoveProp,
    SetProp,
    UpsertEdge,
    UpsertNode,
    matches_property,
)
from ...model.graph.records import (
    Edge,
    EdgeKey,
    Node,
    NodeKey,
    PropertyValue,
)
from ...model.graph.revision import GraphRevision, GraphSlice, revision_from_nodes
from ...model.graph.traversal import (
    incoming as _incoming,
    neighbors as _neighbors,
    outgoing as _outgoing,
    subgraph as _subgraph,
)
from ...ports.graph.reader import GraphReader


class _Properties(Mapping[str, PropertyValue]):
    """Own property values and isolate reads of mutable containers."""

    def __init__(self, props: Mapping[str, PropertyValue]) -> None:
        self._values = {key: self._copy(value) for key, value in props.items()}

    @staticmethod
    def _copy(value: Any) -> Any:
        if type(value) in (str, int, float, bool, type(None)):
            return value
        if isinstance(value, Mapping):
            return {key: _Properties._copy(item) for key, item in value.items()}
        if isinstance(value, list):
            return [_Properties._copy(item) for item in value]
        if isinstance(value, tuple):
            return tuple(_Properties._copy(item) for item in value)
        return deepcopy(value)

    @override
    def __getitem__(self, key: str) -> PropertyValue:
        return self._copy(self._values[key])

    @override
    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    @override
    def __len__(self) -> int:
        return len(self._values)


_EMPTY_PROPERTIES = _Properties({})


def _owned_properties(props: Mapping[str, PropertyValue]) -> _Properties:
    if isinstance(props, _Properties):
        return props
    return _Properties(props) if props else _EMPTY_PROPERTIES


@dataclass(frozen=True)
class _Store:
    nodes: Mapping[NodeKey, Node]
    edges: Mapping[EdgeKey, Edge]

    def __post_init__(self) -> None:
        object.__setattr__(self, "nodes", MappingProxyType(self.nodes))
        object.__setattr__(self, "edges", MappingProxyType(self.edges))

    def __reduce__(self) -> tuple[type[_Store], tuple[dict[NodeKey, Node], dict[EdgeKey, Edge]]]:
        # The memory probe sends a materialized graph to its child process.
        return _Store, (dict(self.nodes), dict(self.edges))


class GraphView(GraphReader):
    """Base store plus an ordered op log.

    Reads replay pending ops over the closest materialized ancestor.
    ``apply`` returns a new view sharing the original history and any
    checkpoint. ``apply``, ``fork``, and
    ``ops_since`` are internal build mechanics for the runner.
    """

    __slots__ = ("_base", "_ops", "_checkpoint", "meta")

    def __init__(
        self,
        base: _Store | None = None,
        ops: tuple[Op, ...] = (),
        meta: Mapping[str, Any] | None = None,
        *,
        checkpoint: tuple[int, _Store] | None = None,
    ) -> None:
        self._base = base if base is not None else _Store({}, {})
        self._ops: tuple[Op, ...] = ops
        self._checkpoint = checkpoint if checkpoint is not None else (0, self._base)
        self.meta: dict[str, object] = dict(meta or {})

    @classmethod
    def empty(cls) -> "GraphView":
        return cls()

    @classmethod
    def from_records(
        cls, nodes: Mapping[NodeKey, Node], edges: Mapping[EdgeKey, Edge]
    ) -> "GraphView":
        """Take a snapshot of an invocation-local Cypher workspace."""
        return cls(
            _Store(
                {
                    key: Node(node.labels, _owned_properties(node.props))
                    for key, node in nodes.items()
                },
                {
                    key: Edge(edge.type, edge.start, edge.end, _owned_properties(edge.props))
                    for key, edge in edges.items()
                },
            )
        )

    @classmethod
    def from_reader(cls, reader: GraphReader) -> "GraphView":
        """Make an application-owned working copy from a stable reader."""
        if isinstance(reader, cls):
            return reader
        return cls.from_records(reader.nodes(), reader.edges())

    # -- mutation (internal build mechanics) ------------------------------

    def apply(self, *ops: Op) -> "GraphView":
        """Return a new view with ``ops`` appended to the log."""
        return GraphView(
            self._base, self._ops + ops, self.meta, checkpoint=self._checkpoint
        )

    # -- GraphReader --------------------------------------------------------

    @override
    def base_revision(self) -> GraphRevision | None:
        return revision_from_nodes(self.nodes())

    def materialize(self) -> tuple[Mapping[NodeKey, Node], Mapping[EdgeKey, Edge]]:
        """Fold pending ops into read-only node and edge maps."""
        store = self._materialized_store()
        return store.nodes, store.edges

    def _materialized_store(self) -> _Store:
        offset, checkpoint = self._checkpoint
        if offset == len(self._ops):
            return checkpoint
        nodes = dict(checkpoint.nodes)
        edges = dict(checkpoint.edges)
        for op in self._ops[offset:]:
            if isinstance(op, SetProp):
                node = nodes.get(op.node)
                if node is not None:
                    nodes[op.node] = Node(
                        node.labels,
                        _Properties({**node.props, op.prop: op.value}),
                    )
            elif isinstance(op, RemoveProp):
                node = nodes.get(op.node)
                if node is not None and op.prop in node.props:
                    props = dict(node.props)
                    del props[op.prop]
                    nodes[op.node] = Node(node.labels, _Properties(props))
            elif isinstance(op, UpsertNode):
                existing = nodes.get(op.key)
                labels = op.labels | (existing.labels if existing else frozenset())
                props: dict[str, PropertyValue] = (
                    dict(existing.props) if existing else {}
                )
                props.update(op.props)
                nodes[op.key] = Node(labels, _Properties(props))
            elif isinstance(op, UpsertEdge):
                existing_edge = edges.get(op.key)
                props = dict(existing_edge.props) if existing_edge else {}
                props.update(op.props)
                edges[op.key] = Edge(
                    op.type, op.start, op.end, _Properties(props)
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
                    and all(matches_property(e.props.get(p), v) for p, v in op.props.items())
                    and (op.start_in is None or e.start in op.start_in)
                    and (op.end_in is None or e.end in op.end_in)
                ]:
                    del edges[key]
            else:
                assert_never(op)
        materialized = _Store(nodes, edges)
        self._checkpoint = (len(self._ops), materialized)
        return materialized

    @override
    def nodes(self) -> Mapping[NodeKey, Node]:
        return self._materialized_store().nodes

    @override
    def edges(self) -> Mapping[EdgeKey, Edge]:
        return self._materialized_store().edges

    @override
    def node(self, key: NodeKey) -> Node | None:
        return self.nodes().get(key)

    @override
    def edge(self, key: EdgeKey) -> Edge | None:
        return self.edges().get(key)

    @override
    def outgoing(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]:
        return _outgoing(self.edges(), key, types=types)

    @override
    def incoming(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]:
        return _incoming(self.edges(), key, types=types)

    @override
    def neighbors(
        self,
        key: NodeKey,
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
    ) -> tuple[NodeKey, ...]:
        return _neighbors(self.edges(), key, types=types, direction=direction)

    @override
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
        return self.apply()


__all__ = ["GraphView"]
