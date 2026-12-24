"""Stamp call-shape properties onto existing CALLS/CALLS_EXTERNAL edges.

Graph-native port of the ``callshape`` Cypher writer. It reads the same
provider-free source extraction (``callshape.shape_rows``) and matches the
same caller path/definition-line plus callee token coordinates, but joins
over graph identities instead of a ``MATCH``/``SET`` statement. Each match
emits an ``UpsertEdge`` carrying only the five shape properties, so previously
stored edge properties are preserved.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import override

from cerberus_bench.reflex import callshape as callshape_mod
from cerberus_bench.reflex.model.graph.changes import Op, UpsertEdge
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, NodeKey
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

_CALL_TYPES = frozenset({"CALLS", "CALLS_EXTERNAL"})


def _prop_eq(props: Mapping[str, object], name: str, value: object) -> bool:
    """Cypher ``=`` semantics: null on either side never matches."""
    actual = props.get(name)
    return actual is not None and value is not None and actual == value


class DeriveCallShapes(Stage):
    manifest = StageManifest(
        name="callshape",
        needs=frozenset({"calls", "external", "external_scip"}),
        produces=frozenset({"callshape"}),
        writes=frozenset(
            {
                WriteClaim.for_edge("CALLS"),
                WriteClaim.for_edge("CALLS_EXTERNAL"),
            }
        ),
        meta_keys=frozenset({"callshape"}),
    )

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        rows = callshape_mod.shape_rows(context.root)

        callers: dict[tuple[object, object], list[NodeKey]] = {}
        for key, node in graph.nodes().items():
            if "Function" not in node.labels:
                continue
            callers.setdefault(
                (node.props.get("path"), node.props.get("line_number")), []
            ).append(key)

        call_edges: dict[NodeKey, list[tuple[EdgeKey, Edge]]] = {}
        for edge_key, edge in graph.edges().items():
            if edge.type in _CALL_TYPES:
                call_edges.setdefault(edge.start, []).append((edge_key, edge))

        ops: list[Op] = []
        for row in rows:
            shape = {
                "arg_count": row["arg_count"],
                "kw_count": row["kw_count"],
                "kw_names": row["kw_names"],
                "star_args": row["star_args"],
                "receiver_kind": row["receiver_kind"],
            }
            for start in callers.get((row["path"], row["caller_line"]), []):
                for edge_key, edge in call_edges.get(start, []):
                    if not (
                        _prop_eq(edge.props, "line_number", row["call_line"])
                        and _prop_eq(edge.props, "call_col", row["call_col"])
                    ):
                        continue
                    ops.append(
                        UpsertEdge(
                            edge_key,
                            edge.type,
                            edge.start,
                            edge.end,
                            shape,
                        )
                    )
        return StageResult(
            ops=tuple(ops),
            meta={
                "callshape": {
                    "rows": len(rows),
                    "stamped": len(ops),
                }
            },
        )


__all__ = ["DeriveCallShapes"]
