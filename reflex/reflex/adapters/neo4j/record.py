"""Portable Cypher records detached from native Neo4j values."""

from collections.abc import Iterator, Mapping
from typing import override

from ...ports.cypher.errors import CypherDriverError
from ...ports.cypher.record import CypherRecord

type PortableValue = (
    None | bool | int | float | str | bytes | bytearray
    | list[PortableValue] | dict[str, PortableValue]
)


def validate_portable_value(value: object, *, path: str = "value") -> PortableValue:
    if value is None or isinstance(value, (bool, int, float, str, bytes, bytearray)):
        return value
    if isinstance(value, list):
        return [
            validate_portable_value(item, path=f"{path}[{index}]")
            for index, item in enumerate(value)
        ]
    if isinstance(value, dict):
        entries: dict[str, PortableValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CypherDriverError(f"Neo4j map at {path} requires string keys")
            entries[key] = validate_portable_value(item, path=f"{path}[{key!r}]")
        return entries
    raise CypherDriverError(
        f"Non-portable Neo4j value at {path}: {type(value).__name__}. "
        "Project explicit scalar, list, or map fields."
    )


class Neo4jRecord(CypherRecord):
    __slots__ = ("_record",)

    def __init__(self, record: Mapping[str, object]) -> None:
        self._record = {
            key: validate_portable_value(value, path=key)
            for key, value in record.items()
        }

    @override
    def __getitem__(self, key: str) -> PortableValue:
        return self._record[key]

    @override
    def __iter__(self) -> Iterator[str]:
        return iter(self._record)

    @override
    def __len__(self) -> int:
        return len(self._record)


__all__ = ["Neo4jRecord", "PortableValue", "validate_portable_value"]
