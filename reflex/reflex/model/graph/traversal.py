"""Pure traversal helpers over graph records."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Literal

from .records import Edge, EdgeKey, Node, NodeKey
from .revision import GraphRevision, GraphSlice


def index_edges(
    edges: Mapping[EdgeKey, Edge],
    *,
    types: frozenset[str] | None = None,
    direction: Literal["out", "in", "both"] = "out",
) -> dict[NodeKey, list[tuple[EdgeKey, Edge]]]:
    """Index keyed incident edges in graph order, including each loop once."""
    index: defaultdict[NodeKey, list[tuple[EdgeKey, Edge]]] = defaultdict(list)
    for key, edge in edges.items():
        if types is not None and edge.type not in types:
            continue
        if direction in ("out", "both"):
            index[edge.start].append((key, edge))
        if direction == "in" or (direction == "both" and edge.end != edge.start):
            index[edge.end].append((key, edge))
    return index


def outgoing(
    edges: Mapping[EdgeKey, Edge],
    key: NodeKey,
    *,
    types: frozenset[str] | None = None,
) -> tuple[Edge, ...]:
    return tuple(
        edge
        for edge in edges.values()
        if edge.start == key and (types is None or edge.type in types)
    )


def incoming(
    edges: Mapping[EdgeKey, Edge],
    key: NodeKey,
    *,
    types: frozenset[str] | None = None,
) -> tuple[Edge, ...]:
    return tuple(
        edge
        for edge in edges.values()
        if edge.end == key and (types is None or edge.type in types)
    )


def neighbors(
    edges: Mapping[EdgeKey, Edge],
    key: NodeKey,
    *,
    types: frozenset[str] | None = None,
    direction: Literal["out", "in", "both"] = "out",
) -> tuple[NodeKey, ...]:
    seen: list[NodeKey] = []
    if direction in ("out", "both"):
        for edge in outgoing(edges, key, types=types):
            if edge.end not in seen:
                seen.append(edge.end)
    if direction in ("in", "both"):
        for edge in incoming(edges, key, types=types):
            if edge.start not in seen:
                seen.append(edge.start)
    return tuple(seen)


def subgraph(
    nodes: Mapping[NodeKey, Node],
    edges: Mapping[EdgeKey, Edge],
    seeds: Iterable[NodeKey],
    *,
    types: frozenset[str] | None = None,
    direction: Literal["out", "in", "both"] = "out",
    depth: int = 1,
    base_revision: GraphRevision | None = None,
) -> GraphSlice:
    frontier = [seed for seed in seeds if seed in nodes]
    selected_nodes = set(frontier)
    selected_edges: dict[EdgeKey, Edge] = {}
    index = index_edges(edges, types=types, direction=direction) if depth > 0 and frontier else {}
    for _ in range(max(depth, 0)):
        if not frontier:
            break
        next_frontier: list[NodeKey] = []
        for key in frontier:
            for edge_key, edge in index.get(key, ()):
                other = edge.end if direction in ("out", "both") and edge.start == key else edge.start
                selected_edges[edge_key] = edge
                if other in nodes and other not in selected_nodes:
                    selected_nodes.add(other)
                    next_frontier.append(other)
        frontier = next_frontier
    return GraphSlice(
        nodes={key: nodes[key] for key in selected_nodes if key in nodes},
        edges=selected_edges,
        base_revision=base_revision,
    )
