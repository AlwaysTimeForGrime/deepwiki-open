"""Shared CLI helpers for published snapshot artifacts."""

from __future__ import annotations

from pathlib import Path

from ..ports.graph.reader import GraphReader
from ..ports.graph.store import GraphStore


def open_snapshot(store: GraphStore, path: Path) -> GraphReader:
    """Resolve and open the published snapshot at ``path``.

    Every artifact failure — missing, unreadable, unstamped, or stale —
    surfaces as ``GraphStoreError`` so each command can report it in its own
    style instead of repeating the reference/open try blocks.
    """
    return store.open(store.reference_for_path(path))


__all__ = ["open_snapshot"]
