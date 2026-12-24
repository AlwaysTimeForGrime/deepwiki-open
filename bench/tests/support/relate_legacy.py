"""Test-owned Neo4j-shaped session wrapper over RelateDriver for parity tests."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Concatenate

from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.ports.cypher.driver import CypherDriver
from cerberus_bench.reflex.ports.cypher.result import CypherResult
from cerberus_bench.reflex.ports.cypher.tx import CypherTx


class _CompatSession:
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
        fn: Callable[Concatenate[_CompatSession, P], T],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        if self._driver is None:
            return fn(self, *args, **kwargs)

        def _in_tx(tx: CypherTx) -> T:
            return fn(_CompatSession(tx, driver=None), *args, **kwargs)

        return self._driver.transact(_in_tx)

    def __enter__(self) -> _CompatSession:
        return self

    def __exit__(
        self,
        exception_type: object,
        exception_value: object,
        traceback: object,
    ) -> None:
        return None


class RelateLegacyDriver:
    """Test-only session/execute wrapper around ``RelateDriver``."""

    def __init__(self, driver: RelateDriver) -> None:
        self._driver = driver

    def session(self, *, database: str | None = None) -> _CompatSession:
        del database
        return _CompatSession(self._driver, self._driver)

    def execute(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> CypherResult:
        return self._driver.execute(query, params)

    def close(self) -> None:
        self._driver.close()

    def __enter__(self) -> RelateLegacyDriver:
        return self

    def __exit__(
        self,
        exception_type: object,
        exception_value: object,
        traceback: object,
    ) -> None:
        self.close()


def connect_legacy_relate(path: Path | str) -> RelateLegacyDriver:
    """Open ``path`` via ``RelateDriver`` for legacy Cypher writer tests."""
    return RelateLegacyDriver(RelateDriver.connect(path))


__all__ = ["RelateLegacyDriver", "connect_legacy_relate"]
