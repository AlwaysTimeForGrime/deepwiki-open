"""Transaction-scoped execution over a Relate connection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, override

from ...ports.cypher.errors import CypherDriverError
from ...ports.cypher.result import CypherResult
from ...ports.cypher.tx import CypherTx
from .result import RelateResult


class RelateTx(CypherTx):
    """Run every callback query on the same Relate connection transaction."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection
        self._active = True

    @property
    def active(self) -> bool:
        """Whether the owning ``transact`` callback is still running."""
        return self._active

    def invalidate(self) -> None:
        """Close this handle after its callback ends (commit or rollback)."""
        self._active = False

    @override
    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        if not self._active:
            raise CypherDriverError("transaction is no longer active")
        return RelateResult(self._connection.execute(query, dict(params or {})))


__all__ = ["RelateTx"]
