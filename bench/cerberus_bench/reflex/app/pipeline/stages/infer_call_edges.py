"""Infer CALLS edges from SCIP symbol identity and AST call sites."""

from __future__ import annotations

from typing import override

from cerberus_bench.reflex import calls as calls_mod
from cerberus_bench.reflex.model.graph.changes import DeleteEdges, Op, UpsertEdge
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

from ._support import funcs_by_path_line


class InferCallEdges(Stage):
    manifest = StageManifest(
        name="calls",
        needs=frozenset({"seed", "scip_index"}),
        produces=frozenset({"calls"}),
        writes=frozenset({WriteClaim.for_edge("CALLS")}),
        meta_keys=frozenset({"calls"}),
    )

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        if context.scip is None:
            raise ValueError("calls stage requires context.scip")
        rows, skipped = calls_mod.call_rows(context.scip, context.root)
        prefix = context.root.as_posix().rstrip("/") + "/"
        funcs = funcs_by_path_line(graph, prefix)
        ops: list[Op] = [
            DeleteEdges(
                "CALLS",
                start_in=frozenset(
                    key for group in funcs.values() for key, _ in group
                ),
            )
        ]
        for row in rows:
            callers = [
                (key, node)
                for key, node in funcs.get(
                    (row["caller_path"], row["caller_line"]), []
                )
                if node.props.get("name") == row["caller_name"]
            ]
            callees = [
                (key, node)
                for key, node in funcs.get(
                    (row["callee_path"], row["callee_line"]), []
                )
                if node.props.get("occurrence_index") == row["callee_occ"]
            ]
            for start, _ in callers:
                for end, _ in callees:
                    ops.append(
                        UpsertEdge(
                            ("CALLS", start, end, row["call_line"], row["call_col"]),
                            "CALLS",
                            start,
                            end,
                            {
                                "line_number": row["call_line"],
                                "call_col": row["call_col"],
                                "confidence_label": "EXTRACTED",
                                "resolution_tier": 1,
                                "source": "pyrefly-scip+ast",
                            },
                        )
                    )
        return StageResult(
            ops=tuple(ops),
            meta={
                "calls": {
                    "rows": len(rows),
                    "skipped": skipped,
                    "ops": len(ops),
                }
            },
        )
