"""Relate implementation of the graph snapshot store port."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import override

import relate

from ...model.graph.snapshot import GraphSnapshot, SnapshotRef, SnapshotTarget
from ...ports.graph.reader import GraphReader
from ...ports.graph.store import (
    GraphStore,
    SnapshotUnavailableError,
    StaleSnapshotError,
    UnstampedSnapshotError,
    require_separate_target,
)
from ..snapshot_reader import SnapshotReader
from .patch import patch_snapshot, property_patch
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


class RelateStore(GraphStore):
    """Publish and open complete ``.rl`` snapshot artifacts atomically."""

    @override
    def publish_derived(
        self, source: SnapshotRef, snapshot: GraphSnapshot, target: SnapshotTarget,
        *, full: bool = False,
    ) -> SnapshotRef:
        require_separate_target(source, target)
        if not full:
            ops = property_patch(self.open(source), snapshot)
            if ops is not None:
                return patch_snapshot(source, target, ops)
        return self.publish(snapshot, target)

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
        return SnapshotReader(snapshot)


__all__ = ["RelateStore", "reference_for_path"]
