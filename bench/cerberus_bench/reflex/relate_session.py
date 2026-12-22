"""Neo4j-driver-shaped session over an embedded relate database.

The reflex stage CLIs were written against ``neo4j.GraphDatabase``;
relate is openCypher-compatible, so this adapter exposes the small slice
of that API the stages use — ``session()``, ``run()``, ``execute_write()``,
``single()``, ``consume()`` — over ``relate.connect``. Parameter syntax
(``$name``) and ``UNWIND`` batches are identical.

Note: relate autocommits each statement, so ``execute_write`` does not
provide neo4j's rollback semantics — it exists for call-site compatibility.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import relate


class _Result:
    """Lazy wrapper giving relate's result a neo4j ``Result`` surface."""

    def __init__(self, result: Any) -> None:
        self._result = result
        self._rows: list[Any] | None = None

    def _materialized(self) -> list[Any]:
        if self._rows is None:
            self._rows = list(self._result)
        return self._rows

    def __iter__(self):
        return iter(self._materialized())

    def single(self) -> Any:
        rows = self._materialized()
        return rows[0] if rows else None

    def consume(self) -> None:
        self._result.consume()


class _Session:
    """``session(database=...)``-compatible wrapper; the database arg is ignored."""

    def __init__(self, db: Any) -> None:
        self._db = db

    def run(self, query: str, **params: Any) -> _Result:
        return _Result(self._db.execute(query, params))

    def execute_write(self, fn: Callable[[_Session], Any]) -> Any:
        return fn(self)

    def __enter__(self) -> _Session:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


class RelateDatabase:
    """Drop-in for the ``GraphDatabase.driver(...)`` return value."""

    def __init__(self, path: Path | str) -> None:
        self._db = relate.connect(str(path))

    def session(self, **_ignored: Any) -> _Session:
        return _Session(self._db)

    def execute(self, query: str, params: dict[str, Any] | None = None) -> Any:
        return self._db.execute(query, params or {})

    def __enter__(self) -> RelateDatabase:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()


def connect(path: Path | str) -> RelateDatabase:
    """Open ``path`` (.rl file) as a driver-shaped database handle."""
    return RelateDatabase(path)
