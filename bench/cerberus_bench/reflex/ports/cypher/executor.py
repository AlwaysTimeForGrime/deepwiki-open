"""Structural execution protocols for Cypher statement batches."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from .result import CypherResult


class Executor(Protocol):
    """Anything that can execute one parameterized Cypher statement."""

    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult: ...


class TransactionRunner(Protocol):
    """Optional atomic transaction scope for a whole statement batch."""

    def transact[T](self, work: Callable[[Executor], T], /) -> T:
        """Run ``work`` against one transaction-scoped executor.

        Implementations commit when ``work`` returns and roll back when it
        raises, propagating the failure.
        """
        ...


__all__ = ["Executor", "TransactionRunner"]
