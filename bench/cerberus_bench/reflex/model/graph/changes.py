"""Graph change operations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .records import EdgeKey, NodeKey


@dataclass(frozen=True)
class SetProp:
    """Set one property on an existing node (the spans stage's write)."""

    node: NodeKey
    prop: str
    value: Any


@dataclass(frozen=True)
class RemoveProp:
    """Remove one property from an existing node (Cypher ``SET n.p = null``).

    A missing node or absent property is a no-op.
    """

    node: NodeKey
    prop: str


@dataclass(frozen=True)
class UpsertNode:
    """MERGE a node by key and SET the given properties."""

    key: NodeKey
    labels: frozenset[str]
    props: Mapping[str, Any]


@dataclass(frozen=True)
class UpsertEdge:
    """MERGE an edge by key and SET the given properties."""

    key: EdgeKey
    type: str
    start: NodeKey
    end: NodeKey
    props: Mapping[str, Any]


@dataclass(frozen=True)
class DeleteNode:
    """Detach-delete a node and every incident edge, including self-loops.

    A missing key is a no-op. Operations later in the same batch observe the
    deletion; the input view is never mutated.
    """

    key: NodeKey


@dataclass(frozen=True)
class DeleteEdges:
    """Delete edges matching a selector.

    ``edge_type`` restricts the type; ``props`` are equality conditions on
    edge properties; ``start_in``/``end_in`` optionally restrict to edges
    whose start/end node is one of the given node keys. An empty set selects
    no edges; None leaves it unrestricted.
    """

    edge_type: str
    props: Mapping[str, Any] = field(default_factory=dict)
    start_in: frozenset[NodeKey] | None = None
    end_in: frozenset[NodeKey] | None = None


Op = SetProp | RemoveProp | UpsertNode | UpsertEdge | DeleteNode | DeleteEdges
