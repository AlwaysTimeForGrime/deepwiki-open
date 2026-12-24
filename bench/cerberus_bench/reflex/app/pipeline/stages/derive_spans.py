"""Derive Function/Class end lines from the Python AST."""

from __future__ import annotations

from typing import override

from cerberus_bench.reflex import spans as spans_mod
from cerberus_bench.reflex.model.graph.changes import Op, SetProp
from cerberus_bench.reflex.model.graph.records import NodeKey
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage


class DeriveSpans(Stage):
    manifest = StageManifest(
        name="spans",
        needs=frozenset({"seed"}),
        produces=frozenset({"spans"}),
        writes=frozenset(
            {WriteClaim.for_prop(frozenset({"Function", "Class"}), "end_line")}
        ),
        meta_keys=frozenset({"spans"}),
    )

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        rows = spans_mod.span_rows(context.root)
        by_key: dict[tuple[str, int], list[NodeKey]] = {}
        for key, node in graph.nodes().items():
            if {"Function", "Class"} & set(node.labels):
                by_key.setdefault(
                    (str(node.props.get("path")), int(node.props.get("line_number") or 0)),
                    [],
                ).append(key)
        ops: list[Op] = []
        for row in rows:
            for key in by_key.get((row["path"], row["line"]), []):
                ops.append(SetProp(key, "end_line", row["end"]))
        return StageResult(
            ops=tuple(ops),
            meta={"spans": {"rows": len(rows), "updates": len(ops)}},
        )
