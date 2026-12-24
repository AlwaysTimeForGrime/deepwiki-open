"""Cypher statement compilation; imports only ``model/`` and ``ports/``.

Emitters produce parameterized statements without executing them. The
``_SNAPSHOT_EMITTERS`` registry is the dialect dispatch point: the
``cypher25`` emitter is registered today, and a future ``cypher5`` emitter
(for example a Neo4j Aura backend) registers under ``CYPHER5`` here
without touching callers. Slice 21 extends this module with an incremental
``compile_ops`` interface alongside ``compile_snapshot``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ..model.graph.changes import Op
from ..model.graph.snapshot import GraphSnapshot
from ..ports.cypher.capabilities import CypherCapabilities
from ..ports.cypher.dialect import CYPHER25
from .cypher25 import emit_ops_cypher25, emit_snapshot_cypher25
from .statement import CompiledStatement


_SNAPSHOT_EMITTERS: dict[
    str, Callable[[GraphSnapshot], tuple[CompiledStatement, ...]]
] = {
    CYPHER25: emit_snapshot_cypher25,
}

_OPS_EMITTERS: dict[
    str,
    Callable[[Iterable[Op], CypherCapabilities], tuple[CompiledStatement, ...]],
] = {
    CYPHER25: emit_ops_cypher25,
}


def compile_snapshot(
    snapshot: GraphSnapshot, *, dialect: str = CYPHER25
) -> tuple[CompiledStatement, ...]:
    """Compile a full snapshot publication into parameterized statements.

    Only validated identifiers appear in query text; all node and edge
    data travels in bound parameters. The returned statements are not
    executed — the caller owns the driver and enforces ``verify`` checks.
    """
    emitter = _SNAPSHOT_EMITTERS.get(dialect)
    if emitter is None:
        raise ValueError(f"no snapshot statement emitter for dialect {dialect!r}")
    return emitter(snapshot)


def compile_ops(
    ops: Iterable[Op],
    *,
    dialect: str = CYPHER25,
    capabilities: CypherCapabilities | None = None,
) -> tuple[CompiledStatement, ...]:
    """Compile an ordered op batch into parameterized statements.

    Emitters preserve operation order for dependent writes and declare the
    per-statement checks the batch runner must enforce. ``capabilities``
    gates engine-specific syntax such as ``UNWIND`` batching; it does not
    select the execution path.
    """
    emitter = _OPS_EMITTERS.get(dialect)
    if emitter is None:
        raise ValueError(f"no op statement emitter for dialect {dialect!r}")
    caps = capabilities if capabilities is not None else CypherCapabilities()
    return emitter(ops, caps)


__all__ = ["CompiledStatement", "compile_ops", "compile_snapshot"]
