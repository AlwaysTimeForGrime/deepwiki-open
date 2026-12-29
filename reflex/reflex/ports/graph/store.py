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


def require_separate_target(source: SnapshotRef, target: SnapshotTarget) -> None:
    """Keep derived publication from replacing the source or one of its aliases."""
    base = source.target.path
    out = target.path
    if base.resolve() == out.resolve() or (
        base.is_file() and out.is_file() and base.samefile(out)
    ):
        raise ValueError("publish to a separate snapshot from the source")


class GraphStore(ABC):
    """Publish complete graph snapshots and open stable readers over them."""

    @abstractmethod
    def publish(self, snapshot: GraphSnapshot, target: SnapshotTarget) -> SnapshotRef:
        """Atomically publish a stamped snapshot and return its stable reference."""

    def publish_derived(
        self, source: SnapshotRef, snapshot: GraphSnapshot, target: SnapshotTarget,
        *, full: bool = False,
    ) -> SnapshotRef:
        """Publish a derived snapshot, allowing stores to optimize compatible changes."""
        require_separate_target(source, target)
        return self.publish(snapshot, target)

    @abstractmethod
    def open(self, reference: SnapshotRef) -> GraphReader:
        """Open the artifact identified by ``reference`` or reject it."""

    def reference_for_path(self, target: Path | str | SnapshotTarget) -> SnapshotRef:
        """Obtain a reference for an already-published local artifact."""
        raise SnapshotUnavailableError(
            f"snapshot store cannot resolve a local artifact path: {target}"
        )
