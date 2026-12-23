"""Graph snapshot store ports and errors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ...model.graph.snapshot import GraphSnapshot, SnapshotRef, SnapshotTarget
from .reader import GraphReader


class GraphStoreError(ValueError):
    """Base error for graph snapshot store operations."""


class SnapshotUnavailableError(GraphStoreError):
    """A snapshot reference does not resolve to an available artifact."""


class StaleSnapshotError(SnapshotUnavailableError):
    """The artifact at the target no longer has the referenced identity."""


class UnstampedSnapshotError(SnapshotUnavailableError):
    """Publication, opening, or evidence binding saw a snapshot without a base revision."""


class GraphStore(ABC):
    """Publish complete graph snapshots and open stable readers over them."""

    @abstractmethod
    def publish(self, snapshot: GraphSnapshot, target: SnapshotTarget) -> SnapshotRef:
        """Atomically publish a stamped snapshot and return its stable reference."""

    @abstractmethod
    def open(self, reference: SnapshotRef) -> GraphReader:
        """Open the artifact identified by ``reference`` or reject it."""

    def reference_for_path(self, target: Path | str | SnapshotTarget) -> SnapshotRef:
        """Obtain a reference for an already-published local artifact."""
        raise SnapshotUnavailableError(
            f"snapshot store cannot resolve a local artifact path: {target}"
        )
