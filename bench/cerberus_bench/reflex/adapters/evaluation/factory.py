"""Concrete workspace factory dispatching exhaustively over EngineName."""

from __future__ import annotations

from collections.abc import Mapping
from typing import assert_never

from ...ports.evaluation.workspace import Workspace, normalize_engine
from .ocg_workspace import OcgWorkspace
from .relate_workspace import RelateSnapshotArchiver, RelateWorkspace


class DefaultWorkspaceFactory:
    """Open an empty invocation-local workspace for a supported engine."""

    def open(
        self, engine: str, config: Mapping[str, object] | None = None
    ) -> Workspace:
        del config  # no engine-specific settings are supported yet
        normalized = normalize_engine(engine)
        match normalized:
            case "relate":
                return RelateWorkspace()
            case "ocg":
                return OcgWorkspace()
            case _ as unreachable:
                assert_never(unreachable)


__all__ = ["DefaultWorkspaceFactory", "RelateSnapshotArchiver"]
