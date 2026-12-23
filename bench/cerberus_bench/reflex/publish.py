"""Compatibility publication helpers over the Relate snapshot adapter.

New code should use ``ports.graph.GraphStore`` and ``adapters.relate.RelateStore``.
These helpers keep path-based callers working until they migrate.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import relate

from .adapters.relate.snapshot import read_snapshot, write_snapshot
from .model.graph.canonical import (
    Normalized,
    _canonical_props,
    normalize_view,
    portable_normalized_view,
)
from .model.graph.records import node_key_of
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


def write_view(view: Any, db: Any) -> None:
    """Populate a fresh database with a materialized graph/snapshot."""
    snapshot = (
        view if isinstance(view, GraphSnapshot) else GraphSnapshot.from_graph(view)
    )
    write_snapshot(snapshot, db)


def publish_view(view: Any, target: Path | str) -> Path:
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


def read_view(db: Any) -> GraphView:
    """Compatibility snapshot read returning the working graph value."""
    snapshot = read_snapshot(db)
    return GraphView.from_records(snapshot.nodes, snapshot.edges)


def normalize_db(db: Any) -> Normalized:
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
