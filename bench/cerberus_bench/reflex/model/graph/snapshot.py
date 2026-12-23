"""Graph snapshot and snapshot reference value types."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .revision import GraphRevision, GraphSlice, revision_from_nodes


@dataclass(frozen=True, slots=True)
class SnapshotTarget:
    """Where a snapshot should be published."""

    path: Path

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path):
            object.__setattr__(self, "path", Path(self.path))


@dataclass(frozen=True, slots=True)
class SnapshotRef:
    """Opaque reference identifying one published artifact.

    The reference is independent of the snapshot's base revision; the
    ``artifact_id`` identifies the bytes actually published at ``target``.
    """

    target: SnapshotTarget
    artifact_id: str


@dataclass(frozen=True, slots=True)
class GraphSnapshot(GraphSlice):
    """A materialized graph value with an optional base revision."""

    @classmethod
    def from_slice(
        cls,
        graph: GraphSlice,
        base_revision: GraphRevision | None = None,
    ) -> "GraphSnapshot":
        return cls(
            nodes=dict(graph.nodes),
            edges=dict(graph.edges),
            base_revision=base_revision if base_revision is not None else graph.base_revision,
        )

    @classmethod
    def from_graph(
        cls,
        graph: Any,
        base_revision: GraphRevision | None = None,
    ) -> "GraphSnapshot":
        """Materialize a working graph/snapshot value into a snapshot."""
        materialize = getattr(graph, "materialize", None)
        if callable(materialize):
            nodes, edges = materialize()
        else:
            nodes_attr = getattr(graph, "nodes")
            edges_attr = getattr(graph, "edges")
            nodes = nodes_attr() if callable(nodes_attr) else nodes_attr
            edges = edges_attr() if callable(edges_attr) else edges_attr
        nodes = dict(nodes)
        edges = dict(edges)
        revision = base_revision
        if revision is None:
            candidate = getattr(graph, "base_revision", None)
            if callable(candidate):
                candidate = candidate()
            if candidate is not None:
                revision = candidate
        if revision is None:
            revision = revision_from_nodes(nodes)
        return cls(nodes=nodes, edges=edges, base_revision=revision)
