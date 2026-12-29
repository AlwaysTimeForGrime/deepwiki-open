"""Read-only traversal over a materialized graph snapshot."""

from collections.abc import Iterable, Mapping
from typing import Literal, override

from ..model.graph.records import Edge, EdgeKey, Node, NodeKey
from ..model.graph.revision import GraphRevision, GraphSlice
from ..model.graph.snapshot import GraphSnapshot
from ..model.graph.traversal import (
    incoming as _incoming,
    neighbors as _neighbors,
    outgoing as _outgoing,
    subgraph as _subgraph,
)
from ..ports.graph.reader import GraphReader


class SnapshotReader(GraphReader):
    """Read-only reader backed by a materialized artifact snapshot."""

    def __init__(self, snapshot: GraphSnapshot) -> None:
        self._snapshot = snapshot

    @override
    def base_revision(self) -> GraphRevision | None:
        return self._snapshot.base_revision

    @override
    def node(self, key: NodeKey) -> Node | None:
        return self._snapshot.nodes.get(key)

    @override
    def edge(self, key: EdgeKey) -> Edge | None:
        return self._snapshot.edges.get(key)

    @override
    def nodes(self) -> Mapping[NodeKey, Node]:
        return self._snapshot.nodes

    @override
    def edges(self) -> Mapping[EdgeKey, Edge]:
        return self._snapshot.edges

    @override
    def outgoing(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]:
        return _outgoing(self._snapshot.edges, key, types=types)

    @override
    def incoming(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]:
        return _incoming(self._snapshot.edges, key, types=types)

    @override
    def neighbors(
        self,
        key: NodeKey,
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
    ) -> tuple[NodeKey, ...]:
        return _neighbors(
            self._snapshot.edges, key, types=types, direction=direction
        )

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
            self._snapshot.nodes,
            self._snapshot.edges,
            seeds,
            types=types,
            direction=direction,
            depth=depth,
            base_revision=self._snapshot.base_revision,
        )


__all__ = ["SnapshotReader"]
