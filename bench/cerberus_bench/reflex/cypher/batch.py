"""Ordered execution of compiled incremental op batches."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from ..model.graph.changes import Op
from ..ports.cypher.capabilities import CypherCapabilities
from ..ports.cypher.dialect import CYPHER25
from ..ports.cypher.executor import Executor, TransactionRunner
from ..ports.cypher.result import CypherResult
from .compiler import compile_ops
from .statement import CompiledStatement


class OpBatchVerificationError(ValueError):
    """A compiled op statement's declared post-check did not hold."""


@dataclass(frozen=True, slots=True)
class OpBatchReport:
    """Outcome of an incremental op batch.

    ``applied`` counts statements whose effects were confirmed before the
    batch stopped. On the execution-only path a failing statement's effect is
    ``unknown`` when the engine may have applied it before reporting the
    error; statements after it are ``unattempted``.
    """

    statements: int
    applied: int
    failed_index: int | None = None
    error: BaseException | None = None
    failed_effect: Literal["none", "unknown"] | None = None
    unattempted: int = 0


def _check_edge_identity(stmt: CompiledStatement, rows: list[dict[str, object]]) -> None:
    expected = stmt.check.expected if stmt.check is not None else {}
    if len(rows) != 1:
        raise OpBatchVerificationError(
            "edge upsert did not resolve exactly one endpoint/identity row"
        )
    row = rows[0]
    if row.get("node_start") != expected.get("start") or row.get(
        "node_end"
    ) != expected.get("end"):
        raise OpBatchVerificationError("edge upsert endpoints did not resolve")
    if row.get("edge_key") is None:
        return
    if (
        row.get("kind") != expected.get("type")
        or row.get("edge_start") != expected.get("start")
        or row.get("edge_end") != expected.get("end")
    ):
        raise OpBatchVerificationError(
            "edge identity is already bound to a different type or endpoints"
        )


def _check_statement(stmt: CompiledStatement, result: CypherResult) -> None:
    check = stmt.check
    if check is None:
        return
    rows = [dict(record) for record in result]
    if check.kind == "edge_identity":
        _check_edge_identity(stmt, rows)
        return
    raise OpBatchVerificationError(f"unknown op check kind {check.kind!r}")


def _run(
    executor: Executor, statements: tuple[CompiledStatement, ...], *, atomic: bool
) -> OpBatchReport:
    applied = 0
    for index, stmt in enumerate(statements):
        try:
            result = executor.execute(stmt.query, dict(stmt.params))
            _check_statement(stmt, result)
            result.consume()
        except Exception as exc:
            if atomic:
                raise
            return OpBatchReport(
                statements=len(statements),
                applied=applied,
                failed_index=index,
                error=exc,
                failed_effect="none" if not stmt.mutates else "unknown",
                unattempted=len(statements) - index - 1,
            )
        applied += 1
    return OpBatchReport(statements=len(statements), applied=applied)


def execute_ops(
    ops: Iterable[Op],
    *,
    dialect: str = CYPHER25,
    capabilities: CypherCapabilities | None = None,
    executor: Executor | None = None,
    runner: TransactionRunner | None = None,
) -> OpBatchReport:
    """Execute an ordered op batch through the selected Cypher path.

    With ``runner`` the whole batch runs inside one transaction-scoped
    executor and any statement or validation failure rolls back. Without a
    runner the batch runs on ``executor`` in autocommit mode and stops at the
    first failure with a report of confirmed, unknown, and unattempted
    effects.
    """
    caps = capabilities if capabilities is not None else CypherCapabilities()
    statements = compile_ops(ops, dialect=dialect, capabilities=caps)
    if runner is not None:
        return runner.transact(lambda tx: _run(tx, statements, atomic=True))
    if executor is None:
        raise ValueError("execute_ops requires an executor when no runner is supplied")
    return _run(executor, statements, atomic=False)


__all__ = ["OpBatchReport", "OpBatchVerificationError", "execute_ops"]
