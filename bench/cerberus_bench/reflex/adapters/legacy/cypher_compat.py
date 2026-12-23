"""Neo4j-shaped legacy driver over the CypherDriver port."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable, TypeVar

from ...ports.cypher.driver import CypherDriver
from ...ports.cypher.result import CypherResult
from ...ports.cypher.tx import CypherTx
from ...ports.legacy.session import LegacyDriver, LegacySession

T = TypeVar("T")

_Executor = CypherDriver | CypherTx


class CypherCompatSession(LegacySession):
    """Legacy session that delegates execution to a driver or transaction."""

    def __init__(
        self,
        executor: _Executor,
        driver: CypherDriver | None = None,
    ) -> None:
        self._executor = executor
        self._driver = driver

    def run(self, query: str, **params: Any) -> CypherResult:
        # Keyword parameters are forwarded as one mapping, unchanged.
        return self._executor.execute(query, params)

    def execute_write(self, fn: Callable[[LegacySession], T]) -> T:
        if self._driver is None:
            # Already inside a transaction: keep using the same transaction.
            return fn(self)
        return self._driver.transact(
            lambda tx: fn(CypherCompatSession(tx, driver=None))
        )

    def __enter__(self) -> "CypherCompatSession":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class CypherCompatDriver(LegacyDriver):
    """Adapt one ``CypherDriver`` to the frozen legacy driver contract."""

    def __init__(
        self,
        driver: CypherDriver,
        *,
        owns_driver: bool = True,
    ) -> None:
        self._driver = driver
        self._owns_driver = owns_driver

    @property
    def driver(self) -> CypherDriver:
        """The wrapped driver, used by composition for dialect/capability checks."""
        return self._driver

    def session(self, *, database: str | None = None) -> LegacySession:
        del database  # accepted for compatibility with the legacy callers
        return CypherCompatSession(self._driver, self._driver)

    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        return self._driver.execute(query, params)

    def close(self) -> None:
        if self._owns_driver:
            self._driver.close()

    def __enter__(self) -> "CypherCompatDriver":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


__all__ = ["CypherCompatDriver", "CypherCompatSession"]
