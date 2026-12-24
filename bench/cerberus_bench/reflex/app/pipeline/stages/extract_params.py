"""Extract parameter metadata onto Function nodes."""

from __future__ import annotations

from typing import override

from cerberus_bench.reflex import params as params_mod
from cerberus_bench.reflex.model.graph.changes import Op, SetProp
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

from ._support import PARAMS_PROPS, funcs_by_path_line


class ExtractParams(Stage):
    manifest = StageManifest(
        name="params",
        needs=frozenset({"seed"}),
        produces=frozenset({"params"}),
        writes=frozenset(
            {WriteClaim.for_prop(frozenset({"Function"}), prop) for prop in PARAMS_PROPS}
        ),
        meta_keys=frozenset({"params"}),
    )

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        rows = params_mod.rows_for(context.root)
        prefix = context.root.as_posix().rstrip("/") + "/"
        funcs = funcs_by_path_line(graph, prefix)
        ops: list[Op] = []
        updated = 0
        for row in rows:
            for key, _node in funcs.get((row["path"], row["line"]), []):
                for prop_name in PARAMS_PROPS:
                    ops.append(SetProp(key, prop_name, row[prop_name]))
                updated += 1
        return StageResult(
            ops=tuple(ops),
            meta={"params": {"rows": len(rows), "nodes": updated}},
        )
