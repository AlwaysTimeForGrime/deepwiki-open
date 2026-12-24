"""Derive INSTANTIATES/INHERITS edges and ExternalClass stubs from SCIP."""

from __future__ import annotations

from typing import override

from cerberus_bench.reflex import enrich as enrich_mod
from cerberus_bench.reflex.model.graph.changes import DeleteEdges, Op, UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

from ._support import funcs_by_path_line, label_nodes_by_path_line


class EnrichInheritance(Stage):
    manifest = StageManifest(
        name="enrich",
        needs=frozenset({"seed", "scip_index"}),
        produces=frozenset({"enrich"}),
        writes=frozenset(
            {
                WriteClaim.for_edge("INSTANTIATES"),
                WriteClaim.for_edge("INHERITS"),
                WriteClaim.for_node("ExternalClass"),
            }
        ),
        meta_keys=frozenset({"enrich"}),
    )

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        if context.scip is None:
            raise ValueError("enrich stage requires context.scip")
        prefix = context.root.as_posix().rstrip("/") + "/"
        classes = {
            (path, line)
            for (path, line), _nodes in label_nodes_by_path_line(
                graph, "Class", prefix
            ).items()
        }
        rows, inherits, external_bases = enrich_mod.enrich_rows(
            context.scip, context.root, classes
        )
        funcs = funcs_by_path_line(graph, prefix)
        class_nodes = label_nodes_by_path_line(graph, "Class", prefix)
        func_keys = frozenset(k for g in funcs.values() for k, _ in g)
        class_keys = frozenset(k for g in class_nodes.values() for k, _ in g)

        ops: list[Op] = [
            # Reconcile unconditionally: with zero replacement rows the
            # deletes still run so removed instantiations/inheritances do
            # not leave stale scip-enrich edges behind.
            DeleteEdges(
                "INSTANTIATES",
                props={"source": "scip-enrich"},
                start_in=func_keys,
            ),
            DeleteEdges(
                "INHERITS",
                props={"source": "scip-enrich"},
                start_in=class_keys,
            ),
        ]
        for row in rows:
            for fk, _ in funcs.get((row["caller_path"], row["caller_line"]), []):
                for ck, _ in class_nodes.get(
                    (row["class_path"], row["class_line"]), []
                ):
                    # The key carries the provenance so a replacement upsert
                    # cannot retag a same-endpoint edge owned by another
                    # writer; endpoint-only keys would collide with it.
                    ops.append(
                        UpsertEdge(
                            ("INSTANTIATES", fk, ck, "scip-enrich"),
                            "INSTANTIATES",
                            fk,
                            ck,
                            {"source": "scip-enrich"},
                        )
                    )
        for row in inherits:
            for ck, _ in class_nodes.get(
                (row["child_path"], row["child_line"]), []
            ):
                for pk, _ in class_nodes.get(
                    (row["parent_path"], row["parent_line"]), []
                ):
                    ops.append(
                        UpsertEdge(
                            ("INHERITS", ck, pk, "scip-enrich"),
                            "INHERITS",
                            ck,
                            pk,
                            {"source": "scip-enrich"},
                        )
                    )
        for row in external_bases:
            ext_key = ("ExternalClass", row["parent_name"])
            ops.append(
                UpsertNode(
                    ext_key,
                    frozenset({"ExternalClass"}),
                    {"name": row["parent_name"]},
                )
            )
            for ck, _ in class_nodes.get(
                (row["child_path"], row["child_line"]), []
            ):
                ops.append(
                    UpsertEdge(
                        ("INHERITS", ck, ext_key, "scip-enrich"),
                        "INHERITS",
                        ck,
                        ext_key,
                        {"source": "scip-enrich"},
                    )
                )
        return StageResult(
            ops=tuple(ops),
            meta={
                "enrich": {
                    "instantiates": len(rows),
                    "inherits": len(inherits),
                    "external_bases": len(external_bases),
                }
            },
        )
