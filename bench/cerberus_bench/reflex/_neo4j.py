"""Shared Neo4j/Relate driver lifecycle, identifier validation, and result helpers."""

from __future__ import annotations

import os
import re
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any, Protocol

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class GraphSession(Protocol):
    """Minimal session surface shared by Neo4j and RelateDatabase."""

    def run(self, query: str, **params: Any) -> Any: ...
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
