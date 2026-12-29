"""Port for layout computation over a numbered undirected multigraph."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from ...model.graph.layout import Point
from ...model.graph.records import NodeKey


@dataclass(frozen=True, slots=True)
class LayoutResult:
    coordinates: Sequence[Point]
    metadata: dict[str, str | int | float]


class LayoutEngine(Protocol):
    def __call__(
        self,
        vertex_count: int,
        edges: Sequence[tuple[int, int]],
        keys: Sequence[NodeKey] | None = None,
    ) -> LayoutResult: ...


__all__ = ["LayoutEngine", "LayoutResult"]
