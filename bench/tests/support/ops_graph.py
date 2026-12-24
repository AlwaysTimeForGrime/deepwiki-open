"""Test-owned helpers for Python-vs-Cypher incremental Op parity.

Required check: run ``tests/test_reflex_ops_differential.py`` whenever
``model/graph/changes.py``, ``app/pipeline/working_graph.py``, or ``cypher/``
changes.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, cast

import relate

from cerberus_bench.reflex.adapters.relate.result import RelateResult
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    Op,
    RemoveProp,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import (
    Edge,
    EdgeKey,
    Node,
    NodeKey,
    node_key_of,
)
from cerberus_bench.reflex.model.graph.revision import revision_from_nodes
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot
from cerberus_bench.reflex.ports.cypher.capabilities import CypherCapabilities
from cerberus_bench.reflex.ports.cypher.dialect import CYPHER25

_NODE_KEY_PROP = "__node_key__"
_EDGE_KEY_PROP = "__edge_key__"


def snapshot_ops(snapshot: GraphSnapshot) -> list[Op]:
    """The ordered op batch that recreates ``snapshot`` incrementally."""
    ops: list[Op] = [
        UpsertNode(key, node.labels, dict(node.props))
        for key, node in snapshot.nodes.items()
    ]
    ops.extend(
        UpsertEdge(key, edge.type, edge.start, edge.end, dict(edge.props))
        for key, edge in snapshot.edges.items()
    )
    return ops


def apply_ops_checked(view: GraphView, ops: Iterable[Op]) -> GraphView:
    """Apply ops to ``view`` with the incremental edge prerequisites enforced."""
    current = view
    for op in ops:
        if isinstance(op, UpsertEdge):
            nodes, edges = current.materialize()
            if op.start not in nodes or op.end not in nodes:
                raise ValueError("edge endpoint does not resolve")
            existing = edges.get(op.key)
            if existing is not None and (
                existing.type != op.type
                or existing.start != op.start
                or existing.end != op.end
            ):
                raise ValueError("edge identity would rebind type or endpoints")
        current = current.apply(op)
    return current


def _thaw(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_thaw(item) for item in value)
    return value


def _node_key_from_json(text: str) -> NodeKey:
    return cast(NodeKey, _thaw(json.loads(text)))


def _edge_key_from_json(text: str) -> EdgeKey:
    return cast(EdgeKey, _thaw(json.loads(text)))


def read_ops_graph(db: Any) -> GraphSnapshot:
    """Read a compile_ops-populated scratch graph, restoring stamped identities."""
    nodes: dict[NodeKey, Node] = {}
    keys_by_id: dict[Any, NodeKey] = {}
    for row in db.execute(
        "MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
    ):
        props = dict(row["props"])
        stamped = props.pop(_NODE_KEY_PROP, None)
        if stamped is not None:
            key = _node_key_from_json(str(stamped))
        else:
            key = node_key_of(row["labels"], props)
        if key in nodes:
            raise ValueError(f"duplicate graph identity {key!r}")
        keys_by_id[row["id"]] = key
        nodes[key] = Node(frozenset(row["labels"]), props)

    edges: dict[EdgeKey, Edge] = {}
    counts: dict[tuple[str, NodeKey, NodeKey], int] = defaultdict(int)
    for row in db.execute(
        """
        MATCH (a)-[r]->(b)
        RETURN elementId(a) AS a, elementId(b) AS b,
               type(r) AS kind, properties(r) AS props
        """
    ):
        start, end = keys_by_id[row["a"]], keys_by_id[row["b"]]
        props = dict(row["props"])
        stamped = props.pop(_EDGE_KEY_PROP, None)
        if stamped is not None:
            key = _edge_key_from_json(str(stamped))
        else:
            group = (row["kind"], start, end)
            number = counts[group]
            counts[group] += 1
            key = (*group, number)
        if key in edges:
            raise ValueError(f"duplicate edge identity {key!r}")
        edges[key] = Edge(row["kind"], start, end, props)
    return GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=revision_from_nodes(nodes),
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return value


def _props_key(props: Mapping[str, Any]) -> str:
    return json.dumps(
        _jsonable(dict(props)),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def canonical_graph(
    nodes: Mapping[NodeKey, Node], edges: Mapping[EdgeKey, Edge]
) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    """Exact, key-preserving canonical form for incremental parity checks."""
    node_items = tuple(
        sorted(
            (
                (key, tuple(sorted(node.labels)), _props_key(node.props))
                for key, node in nodes.items()
            ),
            key=repr,
        )
    )
    edge_items = tuple(
        sorted(
            (
                (key, edge.type, edge.start, edge.end, _props_key(edge.props))
                for key, edge in edges.items()
            ),
            key=repr,
        )
    )
    return node_items, edge_items


class ExecutionOnlyRelate:
    """Execution-only Executor over a private embedded Relate connection."""

    dialect = CYPHER25
    capabilities = CypherCapabilities(
        rollback=False, unwind_batching=True, call_subquery=False
    )

    def __init__(self, path: Path | str) -> None:
        self._connection = relate.connect(str(path))

    def execute(self, query: str, params: Mapping[str, Any] | None = None) -> Any:
        return RelateResult(self._connection.execute(query, dict(params or {})))

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "ExecutionOnlyRelate":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


__all__ = [
    "ExecutionOnlyRelate",
    "apply_ops_checked",
    "canonical_graph",
    "read_ops_graph",
    "snapshot_ops",
]
