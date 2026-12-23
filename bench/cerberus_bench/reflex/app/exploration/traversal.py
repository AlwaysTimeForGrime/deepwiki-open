"""Bounded typed traversal from a selected graph identity."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from ...model.graph.records import EdgeKey, NodeKey
from ...ports.graph.reader import GraphReader

_Direction = Literal["out", "in", "both"]


@dataclass(frozen=True, slots=True)
class TraversalEdge:
    """One distinct snapshot relationship reached during traversal."""

    key: EdgeKey
    type: str
    start: NodeKey
    end: NodeKey
    props: dict[str, Any]
    direction: Literal["out", "in"]
    depth: int


@dataclass(frozen=True, slots=True)
class TraversalResult:
    """Typed edges, reached graph keys, and distinct-label counts."""

    edges: tuple[TraversalEdge, ...]
    nodes: tuple[NodeKey, ...]
    reached: tuple[NodeKey, ...]
    label_summary: dict[str, int]


def _stable_part(value: Any) -> tuple[Any, ...]:
    if isinstance(value, tuple):
        return ("tuple", tuple(_stable_part(item) for item in value))
    if isinstance(value, bool):
        return ("bool", int(value))
    if isinstance(value, (int, float)):
        return ("number", value)
    if isinstance(value, str):
        return ("str", value)
    if value is None:
        return ("none",)
    return (type(value).__name__, repr(value))


def _stable_key(key: tuple[Any, ...]) -> tuple[Any, ...]:
    return tuple(_stable_part(item) for item in key)


def _empty() -> TraversalResult:
    return TraversalResult(edges=(), nodes=(), reached=(), label_summary={})


def traverse(
    graph: GraphReader,
    start: NodeKey,
    *,
    direction: _Direction = "out",
    types: frozenset[str] | set[str] | None = None,
    depth: int = 1,
) -> TraversalResult:
    """Traverse up to ``depth`` hops from ``start`` through ``GraphReader``."""
    if direction not in ("out", "in", "both"):
        raise ValueError(f"invalid traversal direction: {direction}")
    if depth <= 0:
        return _empty()

    type_filter = frozenset(types) if types is not None else None
    nodes_map = graph.nodes()
    if start not in nodes_map:
        return _empty()

    bounded = graph.subgraph(
        [start],
        types=type_filter,
        direction=direction,
        depth=depth,
    )
    if not bounded.edges:
        return _empty()

    ordered_bounded_keys = sorted(bounded.edges, key=_stable_key)
    keys_by_object: dict[int, list[EdgeKey]] = {}
    for bounded_key in ordered_bounded_keys:
        keys_by_object.setdefault(id(bounded.edges[bounded_key]), []).append(
            bounded_key
        )

    visited: set[NodeKey] = {start}
    frontier: list[NodeKey] = [start]
    recorded: dict[EdgeKey, TraversalEdge] = {}

    def resolve_key(edge: Any) -> EdgeKey | None:
        for candidate_key in keys_by_object.get(id(edge), ()):
            if candidate_key not in recorded:
                return candidate_key
        for candidate_key in ordered_bounded_keys:
            if candidate_key in recorded:
                continue
            if bounded.edges[candidate_key] == edge:
                return candidate_key
        return None

    for level in range(1, depth + 1):
        if not frontier:
            break
        next_frontier: list[NodeKey] = []
        for node_key in frontier:
            moves: list[tuple[Literal["out", "in"], Any]] = []
            if direction in ("out", "both"):
                moves.extend(
                    ("out", edge)
                    for edge in graph.outgoing(node_key, types=type_filter)
                )
            if direction in ("in", "both"):
                moves.extend(
                    ("in", edge)
                    for edge in graph.incoming(node_key, types=type_filter)
                )
            for move_direction, edge in moves:
                edge_key = resolve_key(edge)
                if edge_key is None or edge_key not in bounded.edges:
                    continue
                if edge_key in recorded:
                    continue
                target = edge.end if move_direction == "out" else edge.start
                recorded[edge_key] = TraversalEdge(
                    key=edge_key,
                    type=edge.type,
                    start=edge.start,
                    end=edge.end,
                    props=dict(edge.props),
                    direction=move_direction,
                    depth=level,
                )
                if target not in visited:
                    visited.add(target)
                    if target in nodes_map:
                        next_frontier.append(target)
        frontier = next_frontier

    reached = tuple(
        sorted(
            (key for key in visited if key != start and key in nodes_map),
            key=_stable_key,
        )
    )
    label_counts: dict[str, int] = {}
    for key in reached:
        node = nodes_map[key]
        for label in sorted(node.labels):
            label_counts[label] = label_counts.get(label, 0) + 1
    label_summary = {
        label: label_counts[label] for label in sorted(label_counts)
    }
    edges = tuple(recorded[key] for key in sorted(recorded, key=_stable_key))
    return TraversalResult(
        edges=edges,
        nodes=reached,
        reached=reached,
        label_summary=label_summary,
    )


__all__ = ["TraversalEdge", "TraversalResult", "traverse"]
