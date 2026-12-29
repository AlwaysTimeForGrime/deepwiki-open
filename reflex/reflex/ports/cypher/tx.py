"""Transaction-scoped Cypher execution contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any

from .result import CypherResult


class CypherTx(ABC):
    """Queries executed against one open transaction.

    A transaction handle is scoped to the ``CypherDriver.transact()`` callback
    that created it. Once that callback returns — whether the transaction
    commits or rolls back — the handle is no longer active and further
    ``execute`` calls must fail.
    """

    @abstractmethod
    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        """Execute parameterized query text inside this transaction."""
