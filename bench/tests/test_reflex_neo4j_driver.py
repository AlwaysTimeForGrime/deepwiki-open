from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock, Mock

import pytest
from neo4j import READ_ACCESS, WRITE_ACCESS
from neo4j.exceptions import DriverError, Neo4jError
from neo4j.graph import Node, Path, Relationship
from neo4j.spatial import CartesianPoint
from neo4j.time import Date
from neo4j.vector import Vector

from cerberus_bench.reflex.adapters.neo4j.helpers import open_driver
from cerberus_bench.reflex.adapters.neo4j import (
    Neo4jDriver, Neo4jGraphDriver, Neo4jRecord, Neo4jResult,
)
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
    Mock(spec=Node), Mock(spec=Relationship), Mock(spec=Path), object(),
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


@pytest.fixture
def native_driver():
    native = Mock()
    session = native.session.return_value
    tx = session.begin_transaction.return_value
    session.run.side_effect = lambda *args: Cursor({"x": 1})
    tx.run.side_effect = lambda *args: Cursor({"x": 2})
    return native, session, tx


def test_neo4j_driver_execute_lifecycle_and_abandoned_stream_cleanup(native_driver):
    native, session, _ = native_driver
    first_session, abandoned_session = Mock(), Mock()
    first_session.run.return_value = Cursor({"x": 1})
    abandoned_session.run.return_value = Cursor()
    native.session.side_effect = [first_session, abandoned_session]
    driver = Neo4jDriver(native)
    result = driver.execute("RETURN $x", {"x": 1})
    first_session.run.assert_called_once_with("RETURN $x", {"x": 1})
    first_session.close.assert_not_called()
    assert result.single() == {"x": 1}
    first_session.close.assert_called_once_with()
    abandoned = driver.execute("RETURN 2")
    driver.close()
    driver.close()
    native.close.assert_called_once_with()
    abandoned_session.close.assert_called_once_with()
    assert driver.closed
    assert result.single() == {"x": 1}
    with pytest.raises(CypherDriverError, match="closed"):
        abandoned.single()
    with pytest.raises(CypherDriverError, match="closed"):
        driver.execute("RETURN 3")
    with pytest.raises(CypherDriverError, match="closed"):
        driver.transact(lambda tx: tx)
    session.close.assert_not_called()


def test_driver_close_releases_other_resources_if_abandoned_session_close_fails():
    native, broken_session, other_session = Mock(), Mock(), Mock()
    native.session.side_effect = [broken_session, other_session]
    broken_session.close.side_effect = OSError("disconnect")
    driver = Neo4jDriver(native)
    driver.execute("RETURN 1")
    driver.execute("RETURN 2")
    driver.close()
    broken_session.close.assert_called_once_with()
    other_session.close.assert_called_once_with()
    native.close.assert_called_once_with()


@pytest.mark.parametrize("read_only", [False, True])
def test_neo4j_driver_transact_single_attempt_and_escaped_tx(native_driver, read_only):
    native, session, tx = native_driver
    driver = Neo4jDriver(native, owns_driver=False)
    transact = driver.read_transact if read_only else driver.transact
    escaped, result = transact(lambda handle: (handle, handle.execute("RETURN 2")))
    native.session.assert_called_once_with(
        database="neo4j", default_access_mode=READ_ACCESS if read_only else WRITE_ACCESS
    )
    session.begin_transaction.assert_called_once_with()
    tx.commit.assert_called_once_with()
    tx.close.assert_called_once_with()
    session.close.assert_called_once_with()
    with pytest.raises(CypherDriverError, match="no longer active"):
        escaped.execute("RETURN 2")
    with pytest.raises(CypherDriverError, match="closed"):
        result.single()
    driver.close()
    native.close.assert_not_called()


@pytest.mark.parametrize("method", ["transact", "read_transact", "_run_read_stream"])
def test_transact_preserves_primary_exception_when_rollback_and_close_fail(native_driver, method):
    native, session, tx = native_driver
    tx.rollback.side_effect = DriverError("disconnect")
    tx.close.side_effect = DriverError("disconnect")
    session.close.side_effect = DriverError("disconnect")
    error = ValueError("boom")

    def callback(handle):
        raise error

    with pytest.raises(ValueError) as caught:
        getattr(Neo4jDriver(native), method)(callback)
    assert caught.value is error
    session.begin_transaction.assert_called_once_with()
    tx.rollback.assert_called_once_with()
    tx.close.assert_called_once_with()
    session.close.assert_called_once_with()


@pytest.mark.parametrize("error_type", [DriverError, Neo4jError])
@pytest.mark.parametrize("failure", ["open", "submit", "tx_submit", "fetch", "commit"])
def test_neo4j_driver_maps_session_open_submit_fetch_and_commit_errors(
    native_driver, error_type, failure
):
    native, session, tx = native_driver
    driver = Neo4jDriver(native)
    error = error_type("lost")
    if failure == "open":
        native.session.side_effect = error
    elif failure == "submit":
        session.run.side_effect = error
    elif failure == "tx_submit":
        tx.run.side_effect = error
    elif failure == "fetch":
        session.run.side_effect = lambda *args: Cursor(error)
    else:
        tx.commit.side_effect = error
    with pytest.raises(CypherDriverError, match="lost") as caught:
        if failure in {"tx_submit", "commit"}:
            driver.transact(lambda handle: handle.execute("RETURN 1").single())
        else:
            driver.execute("RETURN 1").single()
    assert caught.value.__cause__ is error


def test_neo4j_session_database_override_is_session_local(native_driver):
    native, _, _ = native_driver
    driver = Neo4jGraphDriver(Neo4jDriver(native))
    with driver.session(database="analytics") as session:
        assert session.run("RETURN $x", x=1).single() == {"x": 1}
        assert session.execute_write(lambda tx: tx.run("RETURN 2").single()) == {"x": 2}
    with driver.session() as session:
        session.run("RETURN 1").consume()
    assert [call.kwargs["database"] for call in native.session.call_args_list] == [
        "analytics", "neo4j",
    ]


def test_neo4j_session_write_follows_pending_autocommit_on_same_native_session():
    native, auto_session, other_session = Mock(), Mock(), Mock()
    native.session.side_effect = [auto_session, other_session]
    cursor = Cursor({"x": 1})
    auto_session.run.return_value = cursor
    tx = auto_session.begin_transaction.return_value

    def begin():
        # The native driver drains pending autocommit work at this boundary.
        cursor.consume()
        return tx

    def run(query, params):
        assert cursor.drains == 1
        return Cursor({"x": 1})

    auto_session.begin_transaction.side_effect = begin
    tx.run.side_effect = run
    other_session.begin_transaction.side_effect = AssertionError("opened a second session")
    driver = Neo4jGraphDriver(Neo4jDriver(native))
    with driver.session(database="analytics") as session:
        session.run("CREATE (n:Example) RETURN 1 AS x")
        assert cursor.reads == 0
        result = session.execute_write(
            lambda work: work.run("MATCH (n:Example) RETURN count(*) AS x").single()
        )
        assert result == {"x": 1}
    native.session.assert_called_once_with(database="analytics", default_access_mode=WRITE_ACCESS)
    auto_session.begin_transaction.assert_called_once_with()
    other_session.begin_transaction.assert_not_called()


def test_neo4j_session_execute_write_uses_single_native_tx_and_rolls_back(native_driver):
    native, session, tx = native_driver
    driver = Neo4jGraphDriver(Neo4jDriver(native))
    escaped = []
    error = RuntimeError("abort")

    def work(tx_session, x, *, y):
        escaped.append(tx_session)
        tx_session.run("RETURN $x", x=x).consume()
        tx_session.run("RETURN $y", y=y).consume()
        raise error

    with driver.session() as facade, pytest.raises(RuntimeError) as caught:
        facade.execute_write(work, 1, y=2)
    assert caught.value is error
    session.begin_transaction.assert_called_once_with()
    assert [call.args for call in tx.run.call_args_list] == [
        ("RETURN $x", {"x": 1}), ("RETURN $y", {"y": 2}),
    ]
    session.run.assert_not_called()
    tx.rollback.assert_called_once_with()
    tx.commit.assert_not_called()
    with pytest.raises(CypherDriverError, match="no longer active"):
        escaped[0].run("RETURN 3")


def test_legacy_open_driver_routes_through_connect_neo4j(monkeypatch, native_driver):
    native, _, _ = native_driver
    monkeypatch.setenv("NEO4J_URI", "bolt://example.test")
    monkeypatch.setenv("NEO4J_USERNAME", "test")
    monkeypatch.setenv("NEO4J_PASSWORD", "test")
    factory = Mock(return_value=native)
    monkeypatch.setattr("neo4j.GraphDatabase.driver", factory)
    with open_driver() as driver:
        assert isinstance(driver, Neo4jGraphDriver)
        with driver.session(database="neo4j") as session:
            assert session.run("RETURN 1").single() == {"x": 1}
    factory.assert_called_once_with("bolt://example.test", auth=("test", "test"))
    native.close.assert_called_once_with()
    existing = Mock()
    with open_driver(existing) as driver:
        assert driver is existing
    existing.close.assert_not_called()
