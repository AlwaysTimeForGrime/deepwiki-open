"""Graph reader and snapshot store ports."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from typing import Literal

from ...model.graph.records import Edge, EdgeKey, Node, NodeKey
from ...model.graph.revision import GraphRevision, GraphSlice


class GraphReader(ABC):
    """Stable read view over one materialized graph."""

    @abstractmethod
    def base_revision(self) -> GraphRevision | None:
        """Base revision when stamped; None for an intermediate build view."""

    @abstractmethod
    def node(self, key: NodeKey) -> Node | None: ...

    @abstractmethod
    def edge(self, key: EdgeKey) -> Edge | None: ...

    @abstractmethod
    def nodes(self) -> Mapping[NodeKey, Node]: ...

    @abstractmethod
    def edges(self) -> Mapping[EdgeKey, Edge]: ...

    @abstractmethod
    def outgoing(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]: ...

    @abstractmethod
    def incoming(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]: ...

    @abstractmethod
    def neighbors(
        self,
        key: NodeKey,
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
    ) -> tuple[NodeKey, ...]: ...

    @abstractmethod
    def subgraph(
        self,
        seeds: Iterable[NodeKey],
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
        depth: int = 1,
    ) -> GraphSlice: ...
