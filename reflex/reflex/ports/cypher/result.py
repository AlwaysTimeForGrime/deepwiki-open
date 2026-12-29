"""Cypher query result contract and observable semantics."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from typing import Any

from .record import CypherRecord


class CypherResult(ABC):
    """Lazy result rows with the legacy first-row and drain semantics.

    Semantics pinned for all adapters:

    - Rows are lazy until the result is iterated or ``single()`` is called.
    - Iteration materializes the rows once; repeated iteration yields the same
      rows in query order. Each row is a ``CypherRecord``.
    - ``single()`` returns the first row or ``None`` when empty. It does not
      raise when the result has multiple rows, and leaves the materialized rows
      available for subsequent iteration.
    - ``consume()`` drains the underlying result. On a result that has not yet
      been materialized, later iteration yields no rows. A result already
      materialized by iteration/``single()`` keeps its materialized rows.
    - Results are valid while their owning session or transaction is open; an
      adapter may require materialization before its session/tx closes.
    """

    @abstractmethod
    def __iter__(self) -> Iterator[CypherRecord]: ...

    @abstractmethod
    def single(self) -> CypherRecord | None: ...

    @abstractmethod
    def consume(self) -> Any: ...
