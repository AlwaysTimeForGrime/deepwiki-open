"""Read and write Relate snapshot artifacts using the graph model."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from ...cypher import compile_snapshot
from ...model.graph.records import Edge, Node, NodeKey, node_key_of
from ...model.graph.revision import revision_from_nodes
from ...model.graph.snapshot import GraphSnapshot


def write_snapshot(snapshot: GraphSnapshot, db: Any) -> None:
    """Populate a fresh database with a materialized snapshot.

    Statement emission lives in ``cypher.compile_snapshot``; this adapter
    only executes the compiled statements and enforces the per-row
    endpoint-resolution checks the compiler declares on edge batches.
    """
    for statement in compile_snapshot(snapshot):
        result = db.execute(statement.query, dict(statement.params))
        verify = statement.verify
        if verify is None:
            result.consume()
            continue
        kind, expected = verify
        resolved = Counter((rec["ar"], rec["br"]) for rec in result)
        if resolved != Counter(expected):
            raise ValueError(
                f"publishing {kind} matched an unexpected number of endpoints"
            )


def read_snapshot(db: Any) -> GraphSnapshot:
    """Materialize a graph snapshot from a Relate connection/workspace."""
    nodes: dict[NodeKey, Node] = {}
    keys: dict[Any, NodeKey] = {}
    for row in db.execute(
        "MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
    ):
        key = node_key_of(row["labels"], row["props"])
        if key in nodes:
            raise ValueError(f"duplicate graph identity {key!r}")
        keys[row["id"]] = key
        nodes[key] = Node(frozenset(row["labels"]), row["props"])
    edges: dict[tuple[Any, ...], Edge] = {}
    counts: dict[tuple[str, NodeKey, NodeKey], int] = defaultdict(int)
    for row in db.execute(
        """
        MATCH (a)-[r]->(b)
        RETURN elementId(a) AS a, elementId(b) AS b,
               type(r) AS kind, properties(r) AS props
        """
    ):
        start, end = keys[row["a"]], keys[row["b"]]
        group = (row["kind"], start, end)
        number = counts[group]
        counts[group] += 1
        edges[(*group, number)] = Edge(row["kind"], start, end, row["props"])
    return GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=revision_from_nodes(nodes),
    )


def _snapshot_from_mapping(nodes: dict[NodeKey, Node], edges: dict[Any, Edge]) -> GraphSnapshot:
    return GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=revision_from_nodes(nodes),
    )


__all__ = ["read_snapshot", "write_snapshot"]
