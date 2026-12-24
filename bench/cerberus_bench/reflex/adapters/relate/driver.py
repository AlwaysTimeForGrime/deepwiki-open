"""Native embedded Relate implementation of the Cypher driver port."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, override

import relate

from ...ports.cypher.capabilities import CypherCapabilities
from ...ports.cypher.dialect import CYPHER25
from ...ports.cypher.driver import CypherDriver
from ...ports.cypher.errors import CypherDriverError
from ...ports.cypher.result import CypherResult
from ...ports.cypher.tx import CypherTx
from .result import RelateResult
from .tx import RelateTx


class RelateDriver(CypherDriver):
    """Owns one native Relate connection and its resource lifecycle."""

    dialect = CYPHER25
    capabilities = CypherCapabilities(
        rollback=True,
        unwind_batching=True,
        call_subquery=False,
    )

    def __init__(self, path: Path | str) -> None:
        self._connection = relate.connect(str(path))
        self._closed = False

    @classmethod
    def connect(cls, path: Path | str) -> "RelateDriver":
        """Open a native Relate connection at ``path`` (``:memory:`` or .rl)."""
        return cls(path)

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` has run."""
        return self._closed

    @override
    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        if self._closed:
            raise CypherDriverError("Relate driver is closed")
        return RelateResult(self._connection.execute(query, dict(params or {})))

    @override
    def transact[T](self, fn: Callable[[CypherTx], T]) -> T:
        if self._closed:
            raise CypherDriverError("Relate driver is closed")
        self._connection.begin()
        tx = RelateTx(self._connection)
        try:
            result = fn(tx)
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise
        finally:
            tx.invalidate()
        return result

    @override
    def close(self) -> None:
        if not self._closed:
            self._connection.close()
            self._closed = True


__all__ = ["RelateDriver"]
