"""Lazy, repeatable consumption of a transaction- or session-owned cursor."""

from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from typing import Protocol, override

from neo4j.exceptions import DriverError, Neo4jError

from ...ports.cypher.errors import CypherDriverError
from ...ports.cypher.result import CypherResult
from .record import Neo4jRecord


class _Neo4jCursor(Protocol):
    def __iter__(self) -> Iterator[Mapping[str, object]]: ...
    def consume(self) -> object: ...


class Neo4jResult(CypherResult):
    def __init__(
        self,
        cursor: _Neo4jCursor,
        *,
        is_owner_open: Callable[[], bool] = lambda: True,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        self._cursor = cursor
        self._is_owner_open = is_owner_open
        self._on_close = on_close
        self._rows: list[Neo4jRecord] | None = None
        self._consumed = False
        self._error: CypherDriverError | None = None

    @contextmanager
    def _read_cursor(self) -> Generator[None]:
        if not self._is_owner_open():
            raise CypherDriverError("Neo4j result owner is closed")
        failed = False
        try:
            yield
        except (DriverError, Neo4jError) as error:
            failed = True
            self._error = CypherDriverError(str(error))
            raise self._error from error
        except CypherDriverError as error:
            failed = True
            self._error = error
            raise
        except BaseException:
            failed = True
            raise
        finally:
            close = self._on_close
            self._on_close = None
            if close is not None:
                try:
                    close()
                except Exception as error:
                    if not failed:
                        if isinstance(error, (DriverError, Neo4jError)):
                            raise CypherDriverError(str(error)) from error
                        raise

    @override
    def __iter__(self) -> Iterator[Neo4jRecord]:
        if self._error is not None:
            raise self._error
        if self._consumed:
            return iter(())
        if self._rows is None:
            with self._read_cursor():
                self._rows = [Neo4jRecord(row) for row in self._cursor]
        return iter(self._rows)

    @override
    def single(self) -> Neo4jRecord | None:
        return next(iter(self), None)

    @override
    def consume(self) -> None:
        if self._error is not None:
            raise self._error
        if self._rows is None and not self._consumed:
            with self._read_cursor():
                self._cursor.consume()
                self._consumed = True


__all__ = ["Neo4jResult"]
