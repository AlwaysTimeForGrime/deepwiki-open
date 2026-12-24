"""Shared Neo4j/Relate driver lifecycle, identifier validation, and result helpers."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .adapters.relate.driver import RelateDriver
    from .ports.cypher.driver import CypherDriver
    from .ports.cypher.result import CypherResult
    from .ports.cypher.tx import CypherTx

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class QuerySession(Protocol):
    """Minimal query-only surface shared by Neo4j/Relate sessions and test doubles."""

    def run(self, query: str, **params: Any) -> Any: ...


class GraphSession(QuerySession, Protocol):
    """Minimal session surface shared by Neo4j and RelateDatabase."""

    def execute_write(self, fn: Any) -> Any: ...
    def __enter__(self) -> GraphSession: ...
    def __exit__(self, *exc: Any) -> Any: ...


class GraphDriver(Protocol):
    """Minimal driver surface shared by Neo4j and RelateDatabase."""

    def session(self, *, database: str = ...) -> Any: ...
    def close(self) -> None: ...


@contextmanager
def open_driver(graph_driver: GraphDriver | None = None) -> Generator[GraphDriver]:
    """Yield ``graph_driver`` or open a Neo4j driver and close it on exit."""
    if graph_driver is not None:
        yield graph_driver
        return
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    try:
        yield driver
    finally:
        driver.close()


class _RelateSession:
    def __init__(
        self,
        executor: CypherDriver | CypherTx,
        driver: CypherDriver | None = None,
    ) -> None:
        self._executor = executor
        self._driver = driver

    def run(self, query: str, **params: Any) -> CypherResult:
        return self._executor.execute(query, params)

    def execute_write[T](self, fn: Callable[[_RelateSession], T]) -> T:
        if self._driver is None:
            return fn(self)
        return self._driver.transact(
            lambda tx: fn(_RelateSession(tx, driver=None))
        )

    def __enter__(self) -> _RelateSession:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _RelateGraphDriver:
    def __init__(self, driver: RelateDriver) -> None:
        self._driver = driver

    def session(self, *, database: str = "") -> _RelateSession:
        del database
        return _RelateSession(self._driver, self._driver)

    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        return self._driver.execute(query, params)

    def close(self) -> None:
        self._driver.close()

    def __enter__(self) -> _RelateGraphDriver:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def connect_relate(path: Path | str) -> _RelateGraphDriver:
    """Open an embedded Relate driver adapted to the standalone writer surface."""
    from .adapters.relate.driver import RelateDriver

    return _RelateGraphDriver(RelateDriver.connect(path))


def safe_cypher_ident(name: str) -> str:
    """Validate that ``name`` is a safe Cypher label/relationship/property identifier."""
    if not _IDENT_RE.fullmatch(name):
        raise ValueError(f"invalid Cypher identifier: {name!r}")
    return name


def single_record(result: Any) -> Any:
    """Return ``result.single()`` or raise ``RuntimeError`` when empty."""
    rec = result.single()
    if rec is None:
        raise RuntimeError("expected a single Cypher record, got None")
    return rec


def single_int(result: Any, key: str = "n") -> int:
    """Extract an integer field from ``result.single()``, defaulting to 0 if None."""
    rec = result.single()
    if rec is None:
        return 0
    val = rec[key]
    return int(val) if val is not None else 0
