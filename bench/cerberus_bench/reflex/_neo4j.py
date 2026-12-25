"""Shared Neo4j driver lifecycle and result helpers for legacy writers."""

from __future__ import annotations

import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .ports.cypher.session import GraphDriver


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


class _SingleResult(Protocol):
    """Result surface shared by Neo4j ``Result`` and ``CypherResult``."""

    def single(self) -> Mapping[str, Any] | None: ...


def single_record(result: _SingleResult) -> Mapping[str, Any]:
    """Return ``result.single()`` or raise ``RuntimeError`` when empty."""
    rec = result.single()
    if rec is None:
        raise RuntimeError("expected a single Cypher record, got None")
    return rec


def single_int(result: _SingleResult, key: str = "n") -> int:
    """Extract an integer field from ``result.single()``, defaulting to 0 if None."""
    rec = result.single()
    if rec is None:
        return 0
    val = rec[key]
    return int(val) if val is not None else 0


__all__ = ["open_driver", "single_int", "single_record"]
