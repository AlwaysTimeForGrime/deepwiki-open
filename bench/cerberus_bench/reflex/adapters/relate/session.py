"""Adapt the embedded Relate driver to the legacy session/driver surface."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Concatenate

from ...ports.cypher.driver import CypherDriver
from ...ports.cypher.result import CypherResult
from ...ports.cypher.tx import CypherTx
from .driver import RelateDriver


class RelateSession:
    """Session facade over a ``CypherDriver`` or ``CypherTx`` executor."""

    def __init__(
        self,
        executor: CypherDriver | CypherTx,
        driver: CypherDriver | None = None,
    ) -> None:
        self._executor = executor
        self._driver = driver

    def run(self, query: str, **params: Any) -> CypherResult:
        return self._executor.execute(query, params)

    def execute_write[**P, T](
        self,
        fn: Callable[Concatenate[RelateSession, P], T],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        if self._driver is None:
            return fn(self, *args, **kwargs)
        return self._driver.transact(
            lambda tx: fn(RelateSession(tx, driver=None), *args, **kwargs)
        )

    def __enter__(self) -> RelateSession:
        return self

    def __exit__(
        self,
        exception_type: object,
        exception_value: object,
        traceback: object,
    ) -> None:
        return None


class RelateGraphDriver:
    """Driver facade exposing ``session()``/``execute()``/``close()``."""

    def __init__(self, driver: RelateDriver) -> None:
        self._driver = driver

    def session(self, *, database: str = "") -> RelateSession:
        del database
        return RelateSession(self._driver, self._driver)

    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        return self._driver.execute(query, params)

    def close(self) -> None:
        self._driver.close()

    def __enter__(self) -> RelateGraphDriver:
        return self

    def __exit__(
        self,
        exception_type: object,
        exception_value: object,
        traceback: object,
    ) -> None:
        self.close()


def connect_relate(path: Path | str) -> RelateGraphDriver:
    """Open an embedded Relate driver adapted to the standalone writer surface."""
    return RelateGraphDriver(RelateDriver.connect(path))


__all__ = [
    "RelateGraphDriver",
    "RelateSession",
    "connect_relate",
]
