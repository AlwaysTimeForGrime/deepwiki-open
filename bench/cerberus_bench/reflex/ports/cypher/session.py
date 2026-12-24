"""Session-level Cypher contracts shared by driver adapters and test doubles."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Concatenate, Protocol


class QuerySession(Protocol):
    """Minimal query-only surface shared by Neo4j/Relate sessions and test doubles."""

    def run(self, query: str, **params: Any) -> Any: ...


class GraphSession(QuerySession, Protocol):
    """Minimal session surface shared by Neo4j and RelateDatabase."""

    def execute_write[**P, T](
        self,
        fn: Callable[Concatenate[Any, P], T],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T: ...
    def __enter__(self) -> GraphSession: ...
    def __exit__(
        self,
        exception_type: Any,
        exception_value: Any,
        traceback: Any,
    ) -> Any: ...


class GraphDriver(Protocol):
    """Minimal driver surface shared by Neo4j and RelateDatabase."""

    def session(self, *, database: str = ...) -> GraphSession: ...
    def close(self) -> None: ...


__all__ = ["GraphDriver", "GraphSession", "QuerySession"]
