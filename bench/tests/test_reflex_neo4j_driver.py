from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock, Mock

import pytest
from neo4j.exceptions import DriverError, Neo4jError
from neo4j.graph import Node, Path
from neo4j.spatial import CartesianPoint
from neo4j.time import Date
from neo4j.vector import Vector

from cerberus_bench.reflex.adapters.neo4j import Neo4jRecord, Neo4jResult
from cerberus_bench.reflex.ports.cypher.errors import CypherDriverError


class Cursor:
    def __init__(self, *rows: Mapping[str, object] | Exception) -> None:
        self.rows = iter(rows)
        self.reads = 0
        self.drains = 0

    def __iter__(self) -> Iterator[Mapping[str, object]]:
        self.reads += 1
        for row in self.rows:
            if isinstance(row, Exception):
                raise row
            yield row

    def consume(self) -> object:
        self.drains += 1
        return None


@pytest.mark.parametrize("value", [
    Date(2026, 12, 25), CartesianPoint((1.0, 2.0)), Vector([1.0], "f32"),
    Mock(spec=Node), Mock(spec=Path), object(),
])
def test_neo4j_record_and_result_reject_nested_native_values(value):
    portable = {"ok": [1, "a", {"b": True, "raw": bytearray(b"x")}]}
    assert dict(Neo4jRecord(portable)) == portable
    for cell in (value, [1, {"item": value}]):
        with pytest.raises(CypherDriverError, match="cell"):
            Neo4jRecord({"cell": cell})
        with pytest.raises(CypherDriverError, match="cell"):
            list(Neo4jResult(Cursor({"cell": cell})))


def test_neo4j_result_lazy_single_iter_and_consume_semantics():
    cursor = Cursor({"x": 1}, {"x": 2})
    close = Mock()
    result = Neo4jResult(cursor, on_close=close)
    assert cursor.reads == 0
    assert result.single() == {"x": 1}
    assert list(result) == [{"x": 1}, {"x": 2}]
    assert result.consume() is None
    assert cursor.reads == 1 and cursor.drains == 0
    close.assert_called_once_with()
    assert Neo4jResult(Cursor()).single() is None


def test_drained_result_stays_empty_after_owner_close():
    owner_open = True
    close = Mock()
    cursor = Cursor({"x": 1})
    result = Neo4jResult(cursor, is_owner_open=lambda: owner_open, on_close=close)
    result.consume()
    owner_open = False
    assert list(result) == []
    assert result.single() is None
    assert result.consume() is None
    assert cursor.drains == 1 and cursor.reads == 0
    close.assert_called_once_with()


def test_unread_result_raises_after_owner_close_and_maps_driver_errors():
    cursor = Cursor()
    result = Neo4jResult(cursor, is_owner_open=lambda: False)
    for read in (lambda: list(result), result.single, result.consume):
        with pytest.raises(CypherDriverError, match="closed"):
            read()
    assert cursor.reads == cursor.drains == 0

    for failure in (DriverError("lost"), Neo4jError("lost")):
        close = Mock(side_effect=DriverError("cleanup"))
        cursor = Cursor(failure)
        with pytest.raises(CypherDriverError, match="lost"):
            list(Neo4jResult(cursor, on_close=close))
        close.assert_called_once_with()

        native = MagicMock()
        native.consume.side_effect = failure
        result = Neo4jResult(native, on_close=close)
        with pytest.raises(CypherDriverError, match="lost"):
            result.consume()
        with pytest.raises(CypherDriverError, match="lost"):
            result.single()
        assert close.call_count == 2
        native.__iter__.assert_not_called()


@pytest.mark.parametrize("failure", [Neo4jError("mid-stream"), {"x": [Mock(spec=Node)]}])
@pytest.mark.parametrize("read_first", [list, Neo4jResult.single])
def test_partial_cursor_error_latches_failure_on_open_transaction(failure, read_first):
    cursor = Cursor({"x": 1}, failure, {"x": 3})
    result = Neo4jResult(cursor)
    with pytest.raises(CypherDriverError):
        read_first(result)
    for read in (lambda: list(result), result.single, result.consume):
        with pytest.raises(CypherDriverError):
            read()
    assert cursor.reads == 1 and cursor.drains == 0
