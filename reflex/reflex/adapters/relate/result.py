"""Lazy Relate cursor wrapper implementing the CypherResult contract."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, override

from ...ports.cypher.record import CypherRecord
from ...ports.cypher.result import CypherResult
from .record import RelateRecord


class RelateResult(CypherResult):
    """Materialize Relate cursor rows into ``RelateRecord`` values."""

    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor
        self._rows: list[CypherRecord] | None = None

    def _materialized(self) -> list[CypherRecord]:
        if self._rows is None:
            self._rows = [RelateRecord(row) for row in self._cursor]
        return self._rows

    @override
    def __iter__(self) -> Iterator[CypherRecord]:
        return iter(self._materialized())

    @override
    def single(self) -> CypherRecord | None:
        rows = self._materialized()
        return rows[0] if rows else None

    @override
    def consume(self) -> Any:
        return self._cursor.consume()


__all__ = ["RelateResult"]
