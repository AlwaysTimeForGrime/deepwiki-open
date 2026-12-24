"""Mapping record returned by the embedded Relate driver."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, override

from ...ports.cypher.record import CypherRecord


class RelateRecord(CypherRecord):
    """One Relate row exposed through the nominal CypherRecord contract."""

    __slots__ = ("_record",)

    def __init__(self, record: Mapping[str, Any]) -> None:
        self._record = record

    @override
    def __getitem__(self, key: str) -> Any:
        return self._record[key]

    @override
    def __iter__(self) -> Iterator[str]:
        return iter(self._record)

    @override
    def __len__(self) -> int:
        return len(self._record)


__all__ = ["RelateRecord"]
