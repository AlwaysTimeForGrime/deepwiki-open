"""Session-level Cypher contracts shared by driver adapters and test doubles."""

from __future__ import annotations

from typing import Any, Protocol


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


__all__ = ["GraphDriver", "GraphSession", "QuerySession"]
