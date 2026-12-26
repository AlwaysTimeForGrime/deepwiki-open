"""Neo4j transaction adapter with callback-scoped execution."""

from collections.abc import Callable, Mapping
from typing import Protocol, override

from neo4j.exceptions import DriverError, Neo4jError

from ...ports.cypher.errors import CypherDriverError
from ...ports.cypher.tx import CypherTx
from .result import Neo4jResult, _Neo4jCursor


class _RawTx(Protocol):
    def run(
        self, query: str, parameters: dict[str, object] | None = None
    ) -> _Neo4jCursor: ...


def _native_call[**P, T](
    fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs
) -> T:
    try:
        return fn(*args, **kwargs)
    except (DriverError, Neo4jError) as error:
        raise CypherDriverError(str(error)) from error


class Neo4jTx(CypherTx):
    def __init__(self, tx: _RawTx) -> None:
        self._tx = tx
        self._active = True

    @property
    def active(self) -> bool:
        return self._active

    def invalidate(self) -> None:
        self._active = False

    @override
    def execute(
        self, query: str, params: Mapping[str, object] | None = None
    ) -> Neo4jResult:
        if not self._active:
            raise CypherDriverError("Neo4j transaction is no longer active")
        cursor = _native_call(self._tx.run, query, dict(params or {}))
        return Neo4jResult(cursor, is_owner_open=lambda: self._active)


__all__ = ["Neo4jTx"]
