"""Compatibility publication helpers over the Relate snapshot adapter.

New code should use ``ports.graph.GraphStore`` and ``adapters.relate.RelateStore``.
These helpers keep path-based callers working until they migrate.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Protocol

import relate

from .adapters.relate.snapshot import read_snapshot, write_snapshot
from .model.graph.canonical import (
    Normalized,
    _canonical_props,
    normalize_view,
    portable_normalized_view,
)
from .model.graph.records import node_key_of
from .model.graph.revision import _GraphRecordsSource
from .model.graph.snapshot import GraphSnapshot
from .app.pipeline.working_graph import GraphView

__all__ = [
    "Normalized",
    "normalize_db",
    "normalize_view",
    "portable_normalized_view",
    "publish_view",
    "read_view",
    "write_view",
]


class _RelateRows(Protocol):
    """Iterable row result with the legacy drain semantics."""

    def __iter__(self) -> Iterator[Mapping[str, Any]]: ...

    def consume(self) -> object: ...


class _RelateDb(Protocol):
    """Execution surface shared by ``relate.Connection`` and ``CypherDriver``."""

    def execute(
        self, query: str, params: dict[str, Any] | None = None
    ) -> _RelateRows: ...

    def close(self) -> None: ...


def write_view(view: _GraphRecordsSource, db: _RelateDb) -> None:
    """Populate a fresh database with a materialized graph/snapshot."""
    snapshot = (
        view if isinstance(view, GraphSnapshot) else GraphSnapshot.from_graph(view)
    )
    write_snapshot(snapshot, db)


def publish_view(view: _GraphRecordsSource, target: Path | str) -> Path:
    """Compatibility publication to a fresh ``.rl`` artifact."""
    target = Path(target)
    if target.suffix != ".rl":
        raise ValueError("publication requires a .rl target")
    if not target.parent.is_dir():
        raise ValueError(
            f"publication target directory does not exist: {target.parent}"
        )
    snapshot = (
        view if isinstance(view, GraphSnapshot) else GraphSnapshot.from_graph(view)
    )
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        tmp = Path(directory) / "graph.rl"
        db = relate.connect(str(tmp))
        try:
            write_snapshot(snapshot, db)
        finally:
            db.close()
        os.replace(tmp, target)
    return target


def read_view(db: _RelateDb) -> GraphView:
    """Compatibility snapshot read returning the working graph value."""
    snapshot = read_snapshot(db)
    return GraphView.from_records(snapshot.nodes, snapshot.edges)


def normalize_db(db: _RelateDb) -> Normalized:
    """Canonical (nodes, edges) tuples from a relate database handle."""
    n_out = []
    for row in db.execute(
        "MATCH (n) RETURN labels(n) AS labels, properties(n) AS props"
    ):
        n_out.append(
            (tuple(sorted(row["labels"])), _canonical_props(row["props"]))
        )
    e_out = []
    for row in db.execute(
        """
        MATCH (a)-[r]->(b)
        RETURN labels(a) AS al, properties(a) AS ap,
               type(r) AS t, properties(r) AS rp,
               labels(b) AS bl, properties(b) AS bp
        """
    ):
        e_out.append(
            (
                row["t"],
                node_key_of(row["al"], row["ap"]),
                node_key_of(row["bl"], row["bp"]),
                _canonical_props(row["rp"]),
            )
        )
    return tuple(sorted(n_out)), tuple(sorted(e_out))
