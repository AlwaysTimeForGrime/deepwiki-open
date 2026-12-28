"""Relate-backed invocation-local workspace and unstamped snapshot archiver."""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

from ...model.graph.revision import GraphRecordsSource
from ...model.graph.snapshot import GraphSnapshot
from ...ports.evaluation.workspace import (
    QueryOutcome,
    WorkspaceDiagnostic,
    WorkspaceSeedError,
    validate_access,
)
from ..relate.driver import RelateDriver
from ..relate.snapshot import read_snapshot, write_snapshot


class RelateWorkspace:
    """Baseline invocation-local Relate workspace."""

    engine = "relate"

    def __init__(self) -> None:
        self._db = RelateDriver.connect(":memory:")
        self._closed = False

    def seed(self, graph: GraphRecordsSource) -> None:
        snap = graph if isinstance(graph, GraphSnapshot) else GraphSnapshot.from_graph(graph)
        try:
            write_snapshot(snap, self._db)
        except Exception as exc:
            raise WorkspaceSeedError(f"relate seed failed: {exc}") from exc

    def execute(
        self,
        query: str,
        params: Mapping[str, object] | None = None,
        *,
        access: str = "read",
    ) -> QueryOutcome:
        validate_access(access)
        started = time.perf_counter()
        try:
            result = self._db.execute(query, dict(params or {}))
            rows = tuple(dict(row) for row in result)
        except Exception as exc:
            return QueryOutcome(
                diagnostic=WorkspaceDiagnostic(
                    self.engine,
                    "execute",
                    f"{type(exc).__name__}: {exc}",
                ),
                elapsed_seconds=time.perf_counter() - started,
            )
        return QueryOutcome(rows=rows, elapsed_seconds=time.perf_counter() - started)

    def snapshot(self) -> GraphSnapshot:
        return read_snapshot(self._db)

    def close(self) -> None:
        if not self._closed:
            self._db.close()
            self._closed = True


class RelateSnapshotArchiver:
    """Stage and reopen evaluation ``.rl`` snapshots via Relate."""

    def publish_snapshot(self, snapshot: GraphSnapshot, target: Path) -> Path:
        if target.suffix != ".rl":
            raise ValueError("publication requires a .rl target")
        if not target.parent.is_dir():
            raise ValueError(
                f"publication target directory does not exist: {target.parent}"
            )
        with tempfile.TemporaryDirectory(dir=target.parent) as directory:
            tmp = Path(directory) / "graph.rl"
            with RelateDriver.connect(tmp) as db:
                write_snapshot(snapshot, db)
            os.replace(tmp, target)
        return target

    def publish_and_read(
        self, snapshot: GraphSnapshot, target: Path
    ) -> GraphSnapshot:
        self.publish_snapshot(snapshot, target)
        with RelateDriver.connect(target) as db:
            return read_snapshot(db)


__all__ = ["RelateSnapshotArchiver", "RelateWorkspace"]
