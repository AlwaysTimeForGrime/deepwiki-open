"""Session facade for the standalone Reflex writers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Concatenate

from neo4j import Session

from ...ports.cypher.errors import CypherDriverError
from ...ports.cypher.result import CypherResult
from ...ports.cypher.tx import CypherTx
from .driver import Neo4jDriver


class Neo4jSession:
    def __init__(
        self, executor: Neo4jDriver | CypherTx, driver: Neo4jDriver | None = None,
        *, database: str | None = None,
    ) -> None:
        self._executor = executor
        self._driver = driver
        self._database = database
        self._session: Session | None = None
        self._closed = False

    def _check_open(self) -> None:
        if self._closed:
            raise CypherDriverError("Neo4j session is closed")

    def run(self, query: str, **params: object) -> CypherResult:
        self._check_open()
        if isinstance(self._executor, Neo4jDriver):
            if self._session is None:
                self._session = self._executor._open_session(self._database)
            return self._executor._run_autocommit(
                self._session, query, params, close_on_read=False
            )
        return self._executor.execute(query, params)

    def execute_write[**P, T](
        self, fn: Callable[Concatenate[Neo4jSession, P], T],
        *args: P.args, **kwargs: P.kwargs,
    ) -> T:
        self._check_open()
        if self._driver is None:
            return fn(self, *args, **kwargs)
        return self._driver.transact(
            lambda tx: fn(Neo4jSession(tx), *args, **kwargs),
            database=self._database,
        )

    def close(self) -> None:
        self._closed = True
        if self._session is not None and isinstance(self._executor, Neo4jDriver):
            self._executor._close_session(self._session)

    def __enter__(self) -> Neo4jSession:
        self._check_open()
        return self

    def __exit__(
        self, exception_type: object, exception_value: object, traceback: object,
    ) -> None:
        if exception_type is None:
            self.close()
        else:
            with suppress(Exception):
                self.close()


class Neo4jGraphDriver:
    def __init__(self, driver: Neo4jDriver) -> None:
        self._driver = driver

    def session(self, *, database: str = "") -> Neo4jSession:
        return Neo4jSession(self._driver, self._driver, database=database or None)

    def execute(
        self, query: str, params: Mapping[str, object] | None = None
    ) -> CypherResult:
        return self._driver.execute(query, params)

    def close(self) -> None:
        self._driver.close()

    def __enter__(self) -> Neo4jGraphDriver:
        return self

    def __exit__(
        self, exception_type: object, exception_value: object, traceback: object,
    ) -> None:
        if exception_type is None:
            self.close()
        else:
            with suppress(Exception):
                self.close()


def connect_neo4j(
    uri: str | None = None, auth: tuple[str, str] | None = None,
    *, database: str | None = None,
) -> Neo4jGraphDriver:
    if uri is None:
        if auth is not None:
            raise ValueError("An explicit Neo4j URI is required with explicit authentication")
        return Neo4jGraphDriver(Neo4jDriver.from_env(database=database))
    return Neo4jGraphDriver(Neo4jDriver.connect(uri, auth, database=database or "neo4j"))


__all__ = ["Neo4jGraphDriver", "Neo4jSession", "connect_neo4j"]
