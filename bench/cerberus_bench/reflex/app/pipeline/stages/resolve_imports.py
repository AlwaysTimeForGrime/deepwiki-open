"""Resolve File->File IMPORTS edges from parsed imports."""

from __future__ import annotations

from typing import override

from cerberus_bench.reflex.helpers import imports as imports_mod
from cerberus_bench.reflex.helpers.sources import iter_python_files
from cerberus_bench.reflex.model.graph.changes import DeleteEdges, Op, UpsertEdge
from cerberus_bench.reflex.model.graph.records import file_key
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol, Stage


class ResolveImports(Stage):
    manifest = StageManifest(
        name="imports",
        needs=frozenset({"seed"}),
        produces=frozenset({"imports"}),
        writes=frozenset({WriteClaim.for_edge("IMPORTS")}),
        meta_keys=frozenset({"imports"}),
    )

    @override
    def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
        prefix = context.root.as_posix().rstrip("/") + "/"
        files = iter_python_files(context.root)
        rows = imports_mod.find_import_edges(context.root, files)

        nodes = graph.nodes()
        file_keys = frozenset(
            key
            for key, node in nodes.items()
            if "File" in node.labels
            and str(node.props.get("path") or "").startswith(prefix)
        )
        ops: list[Op] = [
            DeleteEdges(
                "IMPORTS",
                props={"source": "pyrefly-dependency-graph"},
                start_in=file_keys,
            ),
            DeleteEdges(
                "IMPORTS",
                props={"source": "ast-imports"},
                start_in=file_keys,
            ),
        ]
        written = 0
        for row in rows:
            start, end = file_key(row["src"]), file_key(row["dst"])
            if start not in nodes or end not in nodes:
                continue
            ops.append(
                UpsertEdge(
                    ("IMPORTS", start, end),
                    "IMPORTS",
                    start,
                    end,
                    {"source": "ast-imports"},
                )
            )
            written += 1
        return StageResult(
            ops=tuple(ops),
            meta={"imports": {"rows": len(rows), "edges": written}},
        )
