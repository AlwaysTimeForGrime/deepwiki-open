"""Cypher driver contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from typing import Any, ClassVar, TypeVar

from .capabilities import CypherCapabilities
from .result import CypherResult
from .tx import CypherTx

T = TypeVar("T")


class CypherDriver(ABC):
    """Low-level Cypher driver contract owned by the application."""

    dialect: ClassVar[str]
    capabilities: ClassVar[CypherCapabilities]

    @abstractmethod
    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        """Execute query text and parameters in autocommit mode."""

    @abstractmethod
    def transact(self, fn: Callable[[CypherTx], T]) -> T:
        """Run ``fn`` against one transaction.

        Commits on success, rolls back on failure, and propagates the failure.
        The transaction handle passed to ``fn`` is valid only until ``fn``
        returns; adapters must invalidate it when the callback ends, after
        commit or rollback.
        """

    @abstractmethod
    def close(self) -> None:
        """Close the underlying connection."""

    def __enter__(self) -> "CypherDriver":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
