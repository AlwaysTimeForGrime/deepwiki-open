"""Frozen Neo4j-shaped legacy driver/session contracts.

These ports keep the existing legacy writers usable during the migration
window. They are removed together with ``app/legacy_cypher`` once those
callers use the Cypher driver port directly.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from typing import Any, Callable, Protocol, TypeVar

T = TypeVar("T")


class LegacyResult(Protocol):
    """Result surface the legacy writers consume."""

    def __iter__(self) -> Iterator[Mapping[str, Any]]: ...
    def single(self) -> Mapping[str, Any] | None: ...
    def consume(self) -> Any: ...


class LegacySession(ABC):
    """Session surface the legacy writers consume."""

    @abstractmethod
    def run(self, query: str, **params: Any) -> LegacyResult:
        """Run one query, forwarding keyword parameters unchanged."""

    @abstractmethod
    def execute_write(self, fn: Callable[["LegacySession"], T]) -> T:
        """Run ``fn`` against a transaction-backed session for one transaction."""

    @abstractmethod
    def __enter__(self) -> "LegacySession": ...

    @abstractmethod
    def __exit__(self, *exc: object) -> None: ...


class LegacyDriver(ABC):
    """Neo4j-shaped legacy driver surface."""

    @abstractmethod
    def session(self, *, database: str | None = None) -> LegacySession:
        """Return a session; ``database`` is retained for call compatibility."""

    @abstractmethod
    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> LegacyResult:
        """Direct autocommit convenience retained for read/write helpers."""

    @abstractmethod
    def close(self) -> None:
        """Close the wrapped driver."""

    @abstractmethod
    def __enter__(self) -> "LegacyDriver": ...

    @abstractmethod
    def __exit__(self, *exc: object) -> None: ...
