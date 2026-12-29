"""Native Neo4j resources behind the Reflex Cypher driver port."""

from __future__ import annotations

import os
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from threading import Lock
from typing import override

from neo4j import READ_ACCESS, WRITE_ACCESS, Driver, GraphDatabase, Session, Transaction

from ...ports.cypher.capabilities import CypherCapabilities
from ...ports.cypher.dialect import CYPHER5
from ...ports.cypher.driver import CypherDriver
from ...ports.cypher.errors import CypherDriverError
from ...ports.cypher.tx import CypherTx
from .result import Neo4jResult
from .tx import Neo4jTx, _RawTx, _native_call


@contextmanager
def _close_after(close: Callable[[], None]) -> Generator[None]:
    try:
        yield
    except BaseException:
        with suppress(Exception):
            close()
        raise
    else:
        _native_call(close)


class Neo4jDriver(CypherDriver):
    dialect = CYPHER5
    capabilities = CypherCapabilities(rollback=True, unwind_batching=True, call_subquery=True)

    def __init__(
        self, driver: Driver, *, database: str = "neo4j", owns_driver: bool = True
    ) -> None:
        self._driver = driver
        self._database = database
        self._owns_driver = owns_driver
        self._closed = False
        self._lock = Lock()
        self._open_sessions: set[Session] = set()

    @classmethod
    def connect(
        cls, uri: str, auth: tuple[str, str] | None = None, *, database: str = "neo4j"
    ) -> Neo4jDriver:
        return cls(_native_call(GraphDatabase.driver, uri, auth=auth), database=database)

    @classmethod
    def from_env(cls, *, database: str | None = None) -> Neo4jDriver:
        try:
            uri = os.environ["NEO4J_URI"]
            auth = os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]
        except KeyError as error:
            raise CypherDriverError(f"Missing Neo4j configuration: {error.args[0]}") from error
        return cls.connect(uri, auth, database=database or os.getenv("NEO4J_DATABASE") or "neo4j")

    @property
    def closed(self) -> bool:
        return self._closed

    def _open_session(self, database: str | None, access_mode: str = WRITE_ACCESS) -> Session:
        with self._lock:
            if self._closed:
                raise CypherDriverError("Neo4j driver is closed")
            session = _native_call(
                self._driver.session,
                database=database or self._database,
                default_access_mode=access_mode,
            )
            self._open_sessions.add(session)
        return session

    def _is_session_open(self, session: Session) -> bool:
        with self._lock:
            return session in self._open_sessions

    def _close_session(self, session: Session) -> None:
        with self._lock:
            if session not in self._open_sessions:
                return
            self._open_sessions.remove(session)
        _native_call(session.close)

    def _run_autocommit(
        self, session: Session, query: str, params: Mapping[str, object] | None,
        *, close_on_read: bool,
    ) -> Neo4jResult:
        if not self._is_session_open(session):
            raise CypherDriverError("Neo4j session is closed")
        cursor = _native_call(session.run, query, dict(params or {}))
        return Neo4jResult(
            cursor,
            is_owner_open=lambda: self._is_session_open(session),
            on_close=(lambda: self._close_session(session)) if close_on_read else None,
        )

    @override
    def execute(
        self, query: str, params: Mapping[str, object] | None = None,
        *, database: str | None = None,
    ) -> Neo4jResult:
        session = self._open_session(database)
        try:
            return self._run_autocommit(session, query, params, close_on_read=True)
        except BaseException:
            with suppress(Exception):
                self._close_session(session)
            raise

    @contextmanager
    def _session_scope(self, access_mode: str, database: str | None) -> Generator[Session]:
        session = self._open_session(database, access_mode)
        with _close_after(lambda: self._close_session(session)):
            yield session

    def _run_tx[T](self, session: Session, fn: Callable[[Transaction], T]) -> T:
        if not self._is_session_open(session):
            raise CypherDriverError("Neo4j session is closed")
        tx = _native_call(session.begin_transaction)
        with _close_after(tx.close):
            try:
                result = fn(tx)
                _native_call(tx.commit)
            except BaseException:
                with suppress(Exception):
                    tx.rollback()
                raise
            return result

    def _run_session_callback[T](
        self, session: Session, fn: Callable[[CypherTx], T],
    ) -> T:
        def run(native: Transaction) -> T:
            tx = Neo4jTx(native)
            try:
                return fn(tx)
            finally:
                tx.invalidate()

        return self._run_tx(session, run)

    @override
    def transact[T](
        self, fn: Callable[[CypherTx], T], *, database: str | None = None,
    ) -> T:
        with self._session_scope(WRITE_ACCESS, database) as session:
            return self._run_session_callback(session, fn)

    def read_transact[T](
        self, fn: Callable[[CypherTx], T], *, database: str | None = None,
    ) -> T:
        with self._session_scope(READ_ACCESS, database) as session:
            return self._run_session_callback(session, fn)

    def _run_read_stream[T](
        self, fn: Callable[[_RawTx], T], *, database: str | None = None,
    ) -> T:
        with self._session_scope(READ_ACCESS, database) as session:
            return self._run_tx(session, lambda tx: _native_call(fn, tx))

    @override
    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            sessions = self._open_sessions
            self._open_sessions = set()
        for session in sessions:
            with suppress(Exception):
                session.close()
        if self._owns_driver:
            _native_call(self._driver.close)


__all__ = ["Neo4jDriver"]
