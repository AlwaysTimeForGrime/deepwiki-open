"""Relate implementation of the graph snapshot store port."""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal, override

import relate

from ...model.graph.records import Edge, EdgeKey, Node, NodeKey
from ...model.graph.revision import GraphRevision, GraphSlice
from ...model.graph.snapshot import GraphSnapshot, SnapshotRef, SnapshotTarget
from ...model.graph.traversal import (
    incoming as _incoming,
    neighbors as _neighbors,
    outgoing as _outgoing,
    subgraph as _subgraph,
)
from ...ports.graph.reader import GraphReader
from ...ports.graph.store import (
    GraphStore,
    SnapshotUnavailableError,
    StaleSnapshotError,
    UnstampedSnapshotError,
)
from .snapshot import read_snapshot, write_snapshot


def reference_for_path(
    target: Path | str | SnapshotTarget,
) -> SnapshotRef:
    """Obtain a content-addressed reference for an existing snapshot file."""
    path = Path(target.path if isinstance(target, SnapshotTarget) else target)
    if not path.is_file():
        raise SnapshotUnavailableError(
            f"snapshot artifact is missing or unavailable: {path}"
        )
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise SnapshotUnavailableError(
            f"snapshot artifact is missing or unavailable: {path}"
        ) from exc
    digest = hashlib.sha256(data).hexdigest()
    return SnapshotRef(target=SnapshotTarget(path=path), artifact_id=digest)


class _SnapshotReader(GraphReader):
    """Read-only reader backed by a materialized artifact snapshot."""

    def __init__(self, snapshot: GraphSnapshot) -> None:
        self._snapshot = snapshot

    @override
    def base_revision(self) -> GraphRevision | None:
        return self._snapshot.base_revision

    @override
    def node(self, key: NodeKey) -> Node | None:
        return self._snapshot.nodes.get(key)

    @override
    def edge(self, key: EdgeKey) -> Edge | None:
        return self._snapshot.edges.get(key)

    @override
    def nodes(self) -> Mapping[NodeKey, Node]:
        return self._snapshot.nodes

    @override
    def edges(self) -> Mapping[EdgeKey, Edge]:
        return self._snapshot.edges

    @override
    def outgoing(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]:
        return _outgoing(self._snapshot.edges, key, types=types)

    @override
    def incoming(
        self, key: NodeKey, *, types: frozenset[str] | None = None
    ) -> tuple[Edge, ...]:
        return _incoming(self._snapshot.edges, key, types=types)

    @override
    def neighbors(
        self,
        key: NodeKey,
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
    ) -> tuple[NodeKey, ...]:
        return _neighbors(
            self._snapshot.edges, key, types=types, direction=direction
        )

    @override
    def subgraph(
        self,
        seeds: Iterable[NodeKey],
        *,
        types: frozenset[str] | None = None,
        direction: Literal["out", "in", "both"] = "out",
        depth: int = 1,
    ) -> GraphSlice:
        return _subgraph(
            self._snapshot.nodes,
            self._snapshot.edges,
            seeds,
            types=types,
            direction=direction,
            depth=depth,
            base_revision=self._snapshot.base_revision,
        )


class RelateStore(GraphStore):
    """Publish and open complete ``.rl`` snapshot artifacts atomically."""

    @override
    def publish(self, snapshot: GraphSnapshot, target: SnapshotTarget) -> SnapshotRef:
        if snapshot.base_revision is None:
            raise UnstampedSnapshotError(
                "GraphStore.publish requires a snapshot with a base revision"
            )
        path = Path(target.path)
        if path.suffix != ".rl":
            raise ValueError("publication requires a .rl target")
        if not path.parent.is_dir():
            raise ValueError(
                f"publication target directory does not exist: {path.parent}"
            )
        with tempfile.TemporaryDirectory(dir=path.parent) as directory:
            tmp = Path(directory) / "graph.rl"
            db = relate.connect(str(tmp))
            try:
                write_snapshot(snapshot, db)
            finally:
                db.close()
            digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
            os.replace(tmp, path)
        return SnapshotRef(target=SnapshotTarget(path=path), artifact_id=digest)

    @override
    def reference_for_path(
        self, target: Path | str | SnapshotTarget
    ) -> SnapshotRef:
        """Obtain a snapshot reference for an already-published artifact."""
        return reference_for_path(target)

    def reference(
        self, target: Path | str | SnapshotTarget
    ) -> SnapshotRef:
        return self.reference_for_path(target)

    @override
    def open(self, reference: SnapshotRef) -> GraphReader:
        path = Path(reference.target.path)
        if not path.is_file():
            raise SnapshotUnavailableError(
                f"snapshot artifact is missing or unavailable: {path}"
            )
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise SnapshotUnavailableError(
                f"snapshot artifact is missing or unavailable: {path}"
            ) from exc
        digest = hashlib.sha256(data).hexdigest()
        if digest != reference.artifact_id:
            raise StaleSnapshotError(
                f"stale snapshot reference for {path} no longer identifies the artifact"
            )
        # Read from the exact bytes whose identity was validated.
        with tempfile.TemporaryDirectory() as directory:
            copy = Path(directory) / "validated.rl"
            copy.write_bytes(data)
            try:
                db = relate.connect(str(copy))
                try:
                    snapshot = read_snapshot(db)
                finally:
                    db.close()
            except (relate.Error, ValueError) as exc:
                raise SnapshotUnavailableError(
                    f"snapshot artifact is unreadable or corrupt: {path}"
                ) from exc
        if snapshot.base_revision is None:
            raise UnstampedSnapshotError(
                f"unstamped published snapshot {path} has no base revision"
            )
        return _SnapshotReader(snapshot)


__all__ = ["RelateStore", "reference_for_path"]
