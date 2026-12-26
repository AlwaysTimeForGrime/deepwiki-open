"""Read and write Relate snapshot artifacts using the graph model."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping
from typing import Any, Protocol

from ...cypher import compile_snapshot
from ...model.graph.records import Edge, EdgeKey, Node, NodeKey, node_key_of
from ...model.graph.revision import revision_from_nodes
from ...model.graph.snapshot import GraphSnapshot


class _RelateResult(Protocol):
    """Iterable row result with the legacy drain semantics."""

    def __iter__(self) -> Iterator[Mapping[str, Any]]: ...

    def consume(self) -> object: ...


class _RelateExec(Protocol):
    """Execution surface shared by ``relate.Connection`` and ``CypherDriver``."""

    def execute(
        self, query: str, params: dict[str, Any] | None = None
    ) -> _RelateResult: ...


def write_snapshot(snapshot: GraphSnapshot, db: _RelateExec) -> None:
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
        resolved = Counter((rec["ar"], rec["br"]) for rec in result)
        if resolved != Counter(verify.expected_pairs):
            raise ValueError(
                f"publishing {verify.kind} matched an unexpected number of endpoints"
            )


def read_snapshot(db: _RelateExec, *, node_keys: dict[str, NodeKey] | None = None) -> GraphSnapshot:
    """Materialize a graph snapshot from a Relate connection/workspace."""
    nodes: dict[NodeKey, Node] = {}
    keys: dict[str, NodeKey] = {}
    for row in db.execute(
        "MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
    ):
        key = node_key_of(row["labels"], row["props"])
        if key in nodes:
            raise ValueError(f"duplicate graph identity {key!r}")
        keys[row["id"]] = key
        nodes[key] = Node(frozenset(row["labels"]), row["props"])
    edges: dict[EdgeKey, Edge] = {}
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
    snapshot = GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=revision_from_nodes(nodes),
    )
    if node_keys is not None:
        node_keys.update(keys)
    return snapshot


def _snapshot_from_mapping(nodes: dict[NodeKey, Node], edges: dict[EdgeKey, Edge]) -> GraphSnapshot:
    return GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=revision_from_nodes(nodes),
    )


__all__ = ["read_snapshot", "write_snapshot"]
