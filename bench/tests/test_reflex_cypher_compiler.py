"""Slice 18: cypher snapshot statement compilation contracts."""

from __future__ import annotations

import pytest

from cerberus_bench.reflex.cypher import (
    CompiledStatement,
    compile_snapshot,
    safe_cypher_ident,
)
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, Node, NodeKey
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot


def _node(key: NodeKey, name: str) -> Node:
    return Node(
        frozenset({"Function"}),
        {"path": f"{name}.py", "name": name, "line_number": 1},
    )


def _snapshot() -> GraphSnapshot:
    a: NodeKey = ("Function", "a.py", 1)
    b: NodeKey = ("Function", "b.py", 2)
    edge_key: EdgeKey = ("CALLS", a, b, 0)
    return GraphSnapshot(
        nodes={a: _node(a, "a"), b: _node(b, "b")},
        edges={edge_key: Edge("CALLS", a, b, {"line_number": 3})},
        base_revision=None,
    )


def test_compile_snapshot_emits_parameterized_statements() -> None:
    statements = compile_snapshot(_snapshot())
    assert statements
    assert all(isinstance(stmt, CompiledStatement) for stmt in statements)

    creates = [s for s in statements if "CREATE (n:" in s.query]
    assert len(creates) == 1
    assert "`Function`" in creates[0].query
    rows = creates[0].params["rows"]
    assert len(rows) == 2
    # Node data travels in parameters, never in query text.
    for stmt in statements:
        assert "a.py" not in stmt.query
        assert "b.py" not in stmt.query

    edges = [s for s in statements if "CREATE (a)-[r:" in s.query]
    assert len(edges) == 1
    assert "`CALLS`" in edges[0].query
    assert edges[0].verify is not None
    assert edges[0].verify.kind == "CALLS"
    assert len(edges[0].verify.expected_pairs) == 1

    cleanup = statements[-1]
    assert "REMOVE n.`__snapshot_ref__`" in cleanup.query
    assert cleanup.verify is None


def test_compile_snapshot_verify_pairs_match_input_rows() -> None:
    statements = compile_snapshot(_snapshot())
    edge = next(s for s in statements if s.verify is not None)
    assert edge.verify is not None
    assert edge.verify.kind == "CALLS"
    batch = edge.params["rows"]
    assert sorted(edge.verify.expected_pairs) == sorted(
        (row["a_ref"], row["b_ref"]) for row in batch
    )


def test_compile_snapshot_rejects_unknown_dialect() -> None:
    with pytest.raises(ValueError, match="dialect"):
        compile_snapshot(_snapshot(), dialect="cypher5")


def test_compile_snapshot_rejects_edge_with_missing_endpoint() -> None:
    a: NodeKey = ("Function", "a.py", 1)
    ghost: NodeKey = ("Function", "ghost.py", 9)
    edge_key: EdgeKey = ("CALLS", a, ghost, 0)
    snapshot = GraphSnapshot(
        nodes={a: _node(a, "a")},
        edges={edge_key: Edge("CALLS", a, ghost, {})},
        base_revision=None,
    )
    with pytest.raises(ValueError, match="references missing node"):
        compile_snapshot(snapshot)


def test_snap_ref_prop_avoids_input_collision() -> None:
    key: NodeKey = ("Function", "a.py", 1)
    node = Node(
        frozenset({"Function"}),
        {"__snapshot_ref__": "keep-me", "name": "a"},
    )
    snapshot = GraphSnapshot(nodes={key: node}, edges={}, base_revision=None)
    statements = compile_snapshot(snapshot)
    create = next(s for s in statements if "CREATE (n:" in s.query)
    row = create.params["rows"][0]
    assert row["__snapshot_ref__"] == "keep-me"
    assert row["__snapshot_ref___1"] == 0
    cleanup = statements[-1]
    assert "`__snapshot_ref___1`" in cleanup.query


def test_compile_snapshot_batches_nodes() -> None:
    nodes: dict[NodeKey, Node] = {
        ("Function", f"f{i}.py", i): _node(("Function", f"f{i}.py", i), f"f{i}")
        for i in range(501)
    }
    snapshot = GraphSnapshot(nodes=nodes, edges={}, base_revision=None)
    creates = [s for s in compile_snapshot(snapshot) if "CREATE (n:" in s.query]
    assert len(creates) == 2
    assert len(creates[0].params["rows"]) == 500
    assert len(creates[1].params["rows"]) == 1


def test_safe_cypher_ident() -> None:
    assert safe_cypher_ident("Function") == "Function"
    assert safe_cypher_ident("_private9") == "_private9"
    for bad in ("", "9lives", "has-dash", "has space", "semi;colon"):
        with pytest.raises(ValueError, match="invalid Cypher identifier"):
            safe_cypher_ident(bad)
