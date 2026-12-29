"""Write visualization properties on a verified, stamped graph."""

from math import isfinite
from typing import override

from ....model.graph.changes import SetProp
from ....model.graph.layout import (
    COORDINATE_PROPS,
    LAYOUT_SCHEMA,
    LAYOUT_STAMP,
    canonical_layout_json,
    layout_input_fingerprint,
    layout_revision_node,
)
from ....model.pipeline.stage import StageContext, StageManifest, StageResult, WriteClaim
from ....ports.pipeline.layout import LayoutEngine
from ....ports.pipeline.stage import GraphReadProtocol, Stage

STAMPED_GRAPH = "stamped_graph"


class DeriveLayout(Stage):
    def __init__(self, engine: LayoutEngine, labels: frozenset[str]) -> None:
        self._engine = engine
        self.manifest = StageManifest(
            name="layout",
            needs=frozenset({STAMPED_GRAPH}),
            produces=frozenset({"layout"}),
            writes=frozenset({
                *(WriteClaim.for_prop(labels, prop) for prop in COORDINATE_PROPS),
                WriteClaim.for_prop("ReflexRevision", LAYOUT_STAMP),
            }),
        )

    @override
    def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
        revision_key, _ = layout_revision_node(graph)
        if graph.base_revision() is None:
            raise ValueError("layout requires a stamped snapshot")
        ordered = sorted(graph.nodes(), key=canonical_layout_json)
        indices = {key: index for index, key in enumerate(ordered)}
        endpoints = (
            (indices[edge.start], indices[edge.end])
            for edge in graph.edges().values()
        )
        edges = sorted((min(a, b), max(a, b)) for a, b in endpoints)
        result = self._engine(len(ordered), edges, keys=ordered)
        if len(result.coordinates) != len(ordered) or any(
            not isfinite(value) for point in result.coordinates for value in point
        ):
            raise ValueError("layout engine must return finite coordinates for every node")
        ops = [
            SetProp(key, prop, float(value))
            for key, point in zip(ordered, result.coordinates, strict=True)
            for prop, value in zip(COORDINATE_PROPS, point, strict=True)
        ]
        ops.append(SetProp(revision_key, LAYOUT_STAMP, canonical_layout_json({
            **result.metadata,
            "schema_version": LAYOUT_SCHEMA,
            "input_fingerprint": layout_input_fingerprint(graph),
        })))
        return StageResult(ops=tuple(ops))


__all__ = ["DeriveLayout"]
