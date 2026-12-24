"""Slice 22: differential Python-vs-Cypher parity for incremental Op batches.

Required check whenever ``model/graph/changes.py``,
``app/pipeline/working_graph.py``, or ``cypher/`` changes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.adapters.relate.snapshot import read_snapshot, write_snapshot
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.cypher import OpBatchVerificationError, execute_ops
from cerberus_bench.reflex.model.graph.canonical import normalize_view
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    Op,
    RemoveProp,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, Node, NodeKey
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot
from cerberus_bench.reflex.ports.cypher.capabilities import CypherCapabilities
from cerberus_bench.reflex.ports.cypher.executor import Executor
from cerberus_bench.reflex.ports.cypher.result import CypherResult
from support.ops_graph import (
    ExecutionOnlyRelate,
    apply_ops_checked,
    canonical_graph,
    read_ops_graph,
    snapshot_ops,
)

A: NodeKey = ("File", "a.py")
B: NodeKey = ("File", "b.py")
C: NodeKey = ("File", "c.py")
D: NodeKey = ("File", "d.py")
T: NodeKey = ("File", "t.py")
E: NodeKey = ("File", "e.py")
GHOST: NodeKey = ("File", "ghost.py")
LABELS = frozenset({"File"})


class _DriverRunner:
    """Adapt ``RelateDriver.transact`` to the structural TransactionRunner port."""

    def __init__(self, driver: RelateDriver) -> None:
        self._driver = driver

    def transact[T](self, work: Callable[[Executor], T]) -> T:
        return self._driver.transact(lambda tx: work(tx))


def _file(path: str, **props: Any) -> Node:
    return Node(LABELS, {"path": path, **props})


def _base_snapshot() -> GraphSnapshot:
    nodes: dict[NodeKey, Node] = {
        A: _file("a.py", flag=True, note="héllo"),
        B: _file("b.py", count=1),
        C: _file("c.py", flag=1),
        D: _file("d.py"),
        T: _file("t.py", old=True),
    }
    edges: dict[EdgeKey, Edge] = {
        ("LINKS", A, B, 0): Edge("LINKS", A, B, {"kind": "parallel", "n": 1}),
        ("LINKS", A, B, 1): Edge("LINKS", A, B, {"kind": "parallel", "n": 2}),
        ("BOOLINT", A, B, 0): Edge("BOOLINT", A, B, {"flag": True}),
        ("BOOLINT", A, B, 1): Edge("BOOLINT", A, B, {"flag": 1}),
        ("SELF", C, C, 0): Edge("SELF", C, C, {}),
        ("TO_C", B, C, 0): Edge("TO_C", B, C, {}),
        ("FROM_C", C, B, 0): Edge("FROM_C", C, B, {}),
        ("TO_D", A, D, 0): Edge("TO_D", A, D, {}),
        ("FROM_D", D, A, 0): Edge("FROM_D", D, A, {}),
        ("SELF", D, D, 0): Edge("SELF", D, D, {}),
        ("SELF", T, T, 0): Edge("SELF", T, T, {"old": True}),
    }
    return GraphSnapshot(nodes=nodes, edges=edges, base_revision=None)


def _rich_ops() -> tuple[Op, ...]:
    return (
        UpsertNode(E, LABELS, {"path": "e.py", "note": "café", "flag": False}),
        UpsertNode(A, LABELS, {"path": "a.py", "extra": "x"}),
        UpsertEdge(("LINKS", A, B, 2), "LINKS", A, B, {"kind": "parallel", "n": 3}),
        UpsertEdge(("SELF", E, E, 0), "SELF", E, E, {"loop": True, "note": "café"}),
        SetProp(B, "seen", True),
        SetProp(GHOST, "x", 1),
        RemoveProp(B, "count"),
        RemoveProp(B, "absent"),
        DeleteEdges("LINKS", {"kind": "parallel"}, start_in=frozenset({A})),
        DeleteEdges("BOOLINT", {"flag": True}),
        DeleteEdges("LINKS", {}, start_in=frozenset()),
        DeleteEdges("MISSING", {}),
        DeleteNode(D),
        DeleteNode(D),
        DeleteNode(GHOST),
        DeleteNode(T),
        UpsertNode(T, LABELS, {"path": "t.py", "reborn": True}),
        UpsertEdge(("SELF", T, T, 0), "SELF", T, T, {}),
    )


def _expected(base: GraphSnapshot, ops: tuple[Op, ...]) -> GraphView:
    return apply_ops_checked(GraphView.from_records(base.nodes, base.edges), ops)


def _assert_same_graph(left: GraphSnapshot, right: GraphView) -> None:
    nodes, edges = right.materialize()
    assert canonical_graph(left.nodes, left.edges) == canonical_graph(nodes, edges)
    assert normalize_view(left) == normalize_view(right)


def test_transaction_path_matches_graph_view_for_rich_op_sequence() -> None:
    base = _base_snapshot()
    ops = _rich_ops()
    expected = _expected(base, ops)
    driver = RelateDriver.connect(":memory:")
    try:
        init = execute_ops(
            snapshot_ops(base),
            capabilities=driver.capabilities,
            runner=_DriverRunner(driver),
        )
        assert init.failed_index is None
        report = execute_ops(
            ops,
            capabilities=driver.capabilities,
            runner=_DriverRunner(driver),
        )
        assert report.failed_index is None
        assert report.applied == report.statements
        _assert_same_graph(read_ops_graph(driver), expected)
    finally:
        driver.close()


def test_execution_only_path_matches_graph_view_for_rich_op_sequence() -> None:
    base = _base_snapshot()
    ops = _rich_ops()
    expected = _expected(base, ops)
    with ExecutionOnlyRelate(":memory:") as db:
        init = execute_ops(
            snapshot_ops(base),
            capabilities=db.capabilities,
            executor=db,
        )
        assert init.failed_index is None
        report = execute_ops(ops, capabilities=db.capabilities, executor=db)
        assert report.failed_index is None
        assert report.applied == report.statements
        _assert_same_graph(read_ops_graph(db), expected)


def test_snapshot_ops_incremental_matches_compile_snapshot_publication() -> None:
    snapshot = _base_snapshot()
    replay = apply_ops_checked(GraphView.empty(), snapshot_ops(snapshot))
    with ExecutionOnlyRelate(":memory:") as incremental:
        report = execute_ops(
            snapshot_ops(snapshot),
            capabilities=incremental.capabilities,
            executor=incremental,
        )
        assert report.failed_index is None
        inc_graph = read_ops_graph(incremental)
    with ExecutionOnlyRelate(":memory:") as published:
        write_snapshot(snapshot, published)
        pub_graph = read_snapshot(published)

    assert normalize_view(inc_graph) == normalize_view(replay)
    assert normalize_view(pub_graph) == normalize_view(replay)
    assert normalize_view(inc_graph) == normalize_view(pub_graph)
    nodes, edges = replay.materialize()
    assert canonical_graph(inc_graph.nodes, inc_graph.edges) == canonical_graph(nodes, edges)


def test_edge_identity_rebind_is_rejected_on_both_paths() -> None:
    base = _base_snapshot()
    rebind = UpsertEdge(("BOOLINT", A, B, 1), "OTHER", A, B, {})
    driver = RelateDriver.connect(":memory:")
    try:
        execute_ops(
            snapshot_ops(base), capabilities=driver.capabilities, runner=_DriverRunner(driver)
        )
        execute_ops(_rich_ops(), capabilities=driver.capabilities, runner=_DriverRunner(driver))
        before = read_ops_graph(driver)
        with pytest.raises(OpBatchVerificationError, match="different type or endpoints"):
            execute_ops(
                (rebind,), capabilities=driver.capabilities, runner=_DriverRunner(driver)
            )
        after = read_ops_graph(driver)
        assert canonical_graph(after.nodes, after.edges) == canonical_graph(
            before.nodes, before.edges
        )
    finally:
        driver.close()

    with ExecutionOnlyRelate(":memory:") as db:
        execute_ops(snapshot_ops(base), capabilities=db.capabilities, executor=db)
        execute_ops(_rich_ops(), capabilities=db.capabilities, executor=db)
        report = execute_ops((rebind,), capabilities=CypherCapabilities(), executor=db)
        assert report.failed_index == 0
        assert report.failed_effect == "none"
        graph = read_ops_graph(db)
        assert graph.edges[("BOOLINT", A, B, 1)].type == "BOOLINT"


def _failure_ops() -> tuple[Op, ...]:
    return (
        UpsertNode(A, LABELS, {"path": "a.py", "rolled": True}),
        UpsertEdge(("X", A, GHOST, 0), "X", A, GHOST, {}),
        UpsertNode(B, LABELS, {"path": "b.py", "late": True}),
    )


def test_transaction_runner_rolls_back_validation_failure() -> None:
    base = _base_snapshot()
    driver = RelateDriver.connect(":memory:")
    try:
        execute_ops(
            snapshot_ops(base),
            capabilities=driver.capabilities,
            runner=_DriverRunner(driver),
        )
        before = read_ops_graph(driver)
        with pytest.raises(OpBatchVerificationError):
            execute_ops(
                _failure_ops(),
                capabilities=driver.capabilities,
                runner=_DriverRunner(driver),
            )
        after = read_ops_graph(driver)
        assert canonical_graph(after.nodes, after.edges) == canonical_graph(
            before.nodes, before.edges
        )
        assert "rolled" not in after.nodes[A].props
        assert "late" not in after.nodes[B].props
    finally:
        driver.close()


def test_execution_only_stops_at_failed_guard_and_reports_prefix() -> None:
    base = _base_snapshot()
    with ExecutionOnlyRelate(":memory:") as db:
        execute_ops(snapshot_ops(base), capabilities=db.capabilities, executor=db)
        report = execute_ops(
            _failure_ops(), capabilities=CypherCapabilities(), executor=db
        )
        assert report.failed_index == 1
        assert report.applied == 1
        assert report.failed_effect == "none"
        assert report.unattempted == report.statements - report.failed_index - 1

        graph = read_ops_graph(db)
        partial = _expected(base, _failure_ops()[:1])
        nodes, edges = partial.materialize()
        assert canonical_graph(graph.nodes, graph.edges) == canonical_graph(nodes, edges)
        assert "late" not in graph.nodes[B].props


class _ApplyThenFail:
    """Executor that lets one write commit locally, then loses the ack."""

    def __init__(self, inner: ExecutionOnlyRelate, fail_index: int) -> None:
        self._inner = inner
        self._fail_index = fail_index
        self._index = 0

    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        index = self._index
        self._index += 1
        result = self._inner.execute(query, params)
        if index == self._fail_index:
            result.consume()
            raise RuntimeError("acknowledgement lost after apply")
        return result


def test_execution_only_marks_engine_applied_failure_unknown() -> None:
    nodes: dict[NodeKey, Node] = {
        A: _file("a.py"),
        B: _file("b.py"),
    }
    initial = GraphSnapshot(nodes=nodes, edges={}, base_revision=None)
    ops: tuple[Op, ...] = (
        UpsertNode(A, LABELS, {"path": "a.py", "first": True}),
        UpsertNode(B, LABELS, {"path": "b.py", "applied": True}),
        UpsertNode(C, LABELS, {"path": "c.py"}),
    )
    with ExecutionOnlyRelate(":memory:") as db:
        execute_ops(snapshot_ops(initial), capabilities=db.capabilities, executor=db)
        failing = _ApplyThenFail(db, fail_index=1)
        report = execute_ops(
            ops, capabilities=CypherCapabilities(), executor=failing
        )
        assert report.failed_index == 1
        assert report.applied == 1
        assert report.failed_effect == "unknown"
        assert report.unattempted == 1

        graph = read_ops_graph(db)
        # The engine applied statement 1 before the error reached the caller,
        # so the report must not claim an exact committed prefix.
        assert graph.nodes[B].props.get("applied") is True
        assert C not in graph.nodes
        assert report.applied == 1
