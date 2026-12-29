"""Application-owned Stage contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Literal, Protocol

from ...model.graph.records import Edge, EdgeKey, Node, NodeKey
from ...model.graph.revision import GraphRevision
from ...model.pipeline.stage import StageContext, StageManifest, StageResult


class GraphReadProtocol(Protocol):
    """Read-only graph surface a ``Stage`` may rely on.

    Structural subset of ``ports.graph.GraphReader``: enough for stage logic
    without requiring traversal/subgraph support. Defined here so the
    pipeline port never imports the graph port.
    """

    def base_revision(self) -> GraphRevision | None: ...

    def node(self, key: NodeKey) -> Node | None: ...

    def edge(self, key: EdgeKey) -> Edge | None: ...

    def nodes(self) -> Mapping[NodeKey, Node]: ...

    def edges(self) -> Mapping[EdgeKey, Edge]: ...

    def outgoing(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]: ...

    def incoming(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]: ...

    def neighbors(
        self,
        key: NodeKey,
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
    ) -> tuple[NodeKey, ...]: ...


class Stage(ABC):
    """One graph-native pipeline stage.

    Stages receive a stable graph reader and return graph changes plus
    metadata; they never mutate the input graph. This module deliberately
    imports only model types so the port dependency rules keep pipeline as
    its own port package.
    """

    manifest: StageManifest

    @abstractmethod
    def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
        """Read ``graph`` and return declared changes and metadata."""
