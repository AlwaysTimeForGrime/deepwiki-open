"""Slice 21: incremental Op-batch compilation and execution contracts."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from cerberus_bench.reflex.cypher import (
    CompiledStatement,
    compile_ops,
    execute_ops,
)
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    Op,
    RemoveProp,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import EdgeKey, NodeKey
from cerberus_bench.reflex.ports.cypher.capabilities import CypherCapabilities
from cerberus_bench.reflex.ports.cypher.record import CypherRecord
from cerberus_bench.reflex.ports.cypher.result import CypherResult

A: NodeKey = ("File", "a.py")
B: NodeKey = ("File", "b.py")
LABELS = frozenset({"File"})
EDGE_KEY: EdgeKey = ("LINKS", A, B, 0)


def _ops() -> tuple[Op, ...]:
    return (
        UpsertNode(A, LABELS, {"path": "a.py", "note": "héllo"}),
        UpsertNode(B, LABELS, {"path": "b.py"}),
        UpsertEdge(EDGE_KEY, "LINKS", A, B, {"weight": 1, "flag": True}),
        SetProp(A, "seen", 3),
        RemoveProp(B, "missing"),
        DeleteEdges("LINKS", {"flag": True}, start_in=frozenset({A})),
        DeleteNode(B),
    )


def test_compile_ops_rejects_unknown_dialect() -> None:
    with pytest.raises(ValueError, match="dialect"):
        compile_ops(_ops(), dialect="cypher5")


def test_compile_ops_emits_parameterized_statements_for_every_op() -> None:
    statements = compile_ops(_ops(), capabilities=CypherCapabilities())
    assert statements
    assert all(isinstance(stmt, CompiledStatement) for stmt in statements)

    text = "\n".join(stmt.query for stmt in statements)
    assert "MERGE (n {`__node_key__`" in text
    assert "MERGE (a)-[r:`LINKS` {`__edge_key__`" in text
    assert "SET n.`seen` = $value" in text
    assert "REMOVE n.`missing`" in text
    assert "DETACH DELETE n" in text
    assert "DELETE r" in text

    # Data values travel in parameters; only validated identifiers are in text.
    for stmt in statements:
        assert "héllo" not in stmt.query
        assert "a.py" not in stmt.query
        assert "b.py" not in stmt.query

    guards = [stmt for stmt in statements if stmt.check is not None]
    assert len(guards) == 1
    check = guards[0].check
    assert check is not None
    assert check.kind == "edge_identity"
    assert check.expected["type"] == "LINKS"


def test_compile_ops_edge_guard_precedes_write() -> None:
    statements = compile_ops(
        (UpsertEdge(EDGE_KEY, "LINKS", A, B, {}),),
        capabilities=CypherCapabilities(),
    )
    assert len(statements) == 2
    guard, write = statements
    assert guard.check is not None and guard.mutates is False
    assert "OPTIONAL MATCH" in guard.query
    assert "RETURN" in guard.query
    assert "MERGE (a)-[r:`LINKS`" in write.query
    assert write.mutates is True


def test_compile_ops_preserves_dependent_op_order() -> None:
    ops: tuple[Op, ...] = (
        DeleteNode(A),
        UpsertNode(A, LABELS, {"path": "a.py"}),
        UpsertEdge(EDGE_KEY, "LINKS", A, B, {}),
        SetProp(A, "x", 1),
        RemoveProp(A, "x"),
    )
    statements = compile_ops(ops, capabilities=CypherCapabilities())
    queries = [stmt.query for stmt in statements]
    assert any("DETACH DELETE n" in q for q in queries[:1])
    assert any("MERGE (n {`__node_key__`" in q for q in queries[1:2])
    edge_guard = next(i for i, q in enumerate(queries) if "OPTIONAL MATCH" in q)
    edge_write = next(i for i, q in enumerate(queries) if "MERGE (a)-[r:`LINKS`" in q)
    set_index = next(i for i, q in enumerate(queries) if "SET n.`x`" in q)
    remove_index = next(i for i, q in enumerate(queries) if "REMOVE n.`x`" in q)
    assert edge_guard < edge_write < set_index < remove_index


def test_compile_ops_unwind_batching_is_capability_gated() -> None:
    ops: tuple[Op, ...] = (
        UpsertNode(A, LABELS, {}),
        UpsertNode(B, LABELS, {}),
        UpsertNode(("File", "c.py"), frozenset({"Other"}), {}),
        DeleteNode(A),
        DeleteNode(B),
    )
    batched = compile_ops(
        ops, capabilities=CypherCapabilities(unwind_batching=True)
    )
    assert sum("UNWIND $rows" in stmt.query for stmt in batched) == 2
    node_batch = next(stmt for stmt in batched if "MERGE (n {`__node_key__`: row.node_key})" in stmt.query)
    assert len(node_batch.params["rows"]) == 2
    delete_batch = next(stmt for stmt in batched if "DETACH DELETE n" in stmt.query)
    assert "UNWIND $rows" in delete_batch.query
    assert len(delete_batch.params["rows"]) == 2

    fallback = compile_ops(ops, capabilities=CypherCapabilities())
    assert all("UNWIND" not in stmt.query for stmt in fallback)
    assert sum("MERGE (n {`__node_key__`: $node_key})" in stmt.query for stmt in fallback) == 3
    assert sum("DETACH DELETE n" in stmt.query for stmt in fallback) == 2


class _Record(CypherRecord):
    def __init__(self, row: Mapping[str, Any]) -> None:
        self._row = dict(row)

    def __getitem__(self, key: str) -> Any:
        return self._row[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._row)

    def __len__(self) -> int:
        return len(self._row)


class _Result(CypherResult):
    def __init__(self, rows: list[Mapping[str, Any]] | None = None) -> None:
        self._rows = [_Record(row) for row in rows or []]

    def __iter__(self) -> Iterator[CypherRecord]:
        return iter(self._rows)

    def single(self) -> CypherRecord | None:
        return self._rows[0] if self._rows else None

    def consume(self) -> Any:
        return None


class _Executor:
    def __init__(self, *, fail_at: int | None = None) -> None:
        self.calls: list[tuple[str, Mapping[str, Any]]] = []
        self.fail_at = fail_at

    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        index = len(self.calls)
        self.calls.append((query, dict(params or {})))
        if self.fail_at == index:
            raise RuntimeError("engine failed")
        bound = dict(params or {})
        if "OPTIONAL MATCH" in query and "edge_key" in bound:
            return _Result(
                [
                    {
                        "node_start": bound["start_key"],
                        "node_end": bound["end_key"],
                        "edge_start": None,
                        "edge_end": None,
                        "kind": None,
                        "edge_key": None,
                    }
                ]
            )
        return _Result()


class _Runner:
    def __init__(self, executor: _Executor) -> None:
        self.executor = executor
        self.transactions = 0

    def transact[T](self, work: Any) -> T:
        self.transactions += 1
        return work(self.executor)


def test_execute_ops_uses_one_runner_for_the_whole_batch() -> None:
    executor = _Executor()
    runner = _Runner(executor)
    report = execute_ops(
        _ops(),
        dialect="cypher25",
        capabilities=CypherCapabilities(),
        executor=executor,
        runner=runner,
    )
    assert runner.transactions == 1
    assert report.applied == report.statements
    assert report.failed_index is None
    assert len(executor.calls) == report.statements


def test_execute_ops_execution_only_stops_and_reports_unknown_effect() -> None:
    executor = _Executor(fail_at=1)
    report = execute_ops(
        _ops(),
        dialect="cypher25",
        capabilities=CypherCapabilities(),
        executor=executor,
    )
    assert report.failed_index == 1
    assert report.applied == 1
    assert report.failed_effect == "unknown"
    assert report.unattempted == report.statements - 2
    assert len(executor.calls) == 2
