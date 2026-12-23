"""Application-owned Stage contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ...model.pipeline.stage import StageContext, StageManifest, StageResult


class Stage(ABC):
    """One graph-native pipeline stage.

    Stages receive a stable graph reader (a ``ports.graph.GraphReader``) and
    return graph changes plus metadata; they never mutate the input graph.
    This module deliberately imports only model types so the port dependency
    rules keep pipeline as its own port package.
    """

    manifest: StageManifest

    @abstractmethod
    def run(self, graph: Any, context: StageContext) -> StageResult:
        """Read ``graph`` and return declared changes and metadata."""
