"""Derive ExternalFunction nodes and CALLS_EXTERNAL edges from SCIP.

Graph-native port of ``external_scip.main --write``. Rows come from the
shared provider-free ``external_call_rows`` helper; this stage owns only
the graph writes:

- ``ExternalFunction`` nodes are upserted by ``qualified_name`` with
  ``name``/``module``/``lang`` props.
- Prior SCIP-sourced ``CALLS_EXTERNAL`` edges are deleted only for
  ``Function`` callers under the active root — LSP observations and
  out-of-root edges keep their provenance.
- Each observation merges on endpoints plus ``line_number``, ``call_col``,
  and ``source='pyrefly-scip-external'``. Caller matching fans out over
  every ``Function`` node sharing ``(path, line_number, name)``, exactly
  like the legacy ``MATCH``.
"""

from __future__ import annotations

from typing import Any, override

from cerberus_bench.reflex.helpers.external_scip import external_call_rows
from cerberus_bench.reflex.indexcheck import require_consistent
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    Op,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import NodeKey, external_key
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

from ._support import calls_external_key

SCIP_CALL_SOURCE = "pyrefly-scip-external"


class DeriveExternalScip(Stage):
    """Port of ``external_scip.main --write`` as a graph-native stage."""

    manifest = StageManifest(
        name="external_scip",
        needs=frozenset({"seed", "scip_index"}),
        produces=frozenset({"external_scip"}),
        writes=frozenset(
            {
                WriteClaim.for_node("ExternalFunction"),
                WriteClaim.for_edge("CALLS_EXTERNAL"),
            }
        ),
        meta_keys=frozenset({"external_scip"}),
    )

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        if context.scip is None:
            raise ValueError("external_scip stage requires context.scip")
        index = context.scip
        require_consistent(index, "<scip-index>")
        root = context.root

        nodes, edges, skipped_ambiguous, skipped_noncall = external_call_rows(
            index, root
        )

        graph_nodes = graph.nodes()
        graph_edges = graph.edges()

        # Function callers under the active root own the reconciled edges.
        root_prefix = root.as_posix() + "/"
        root_func_keys = frozenset(
            key
            for key, node in graph_nodes.items()
            if "Function" in node.labels
            and str(node.props.get("path") or "").startswith(root_prefix)
        )

        # Edges the delete removes cannot satisfy a MERGE match: legacy
        # deletes first, so a recreated observation loses extra props.
        deleted_keys = {
            edge_key
            for edge_key, edge in graph_edges.items()
            if edge.type == "CALLS_EXTERNAL"
            and edge.props.get("source") == SCIP_CALL_SOURCE
            and edge.start in root_func_keys
        }

        ops: list[Op] = []
        for qual, props in nodes.items():
            ops.append(
                UpsertNode(
                    external_key(qual),
                    frozenset({"ExternalFunction"}),
                    {
                        "qualified_name": props["qualified_name"],
                        "name": props["name"],
                        "module": props["module"],
                        "lang": "python",
                    },
                )
            )
        ops.append(
            DeleteEdges(
                "CALLS_EXTERNAL",
                props={"source": SCIP_CALL_SOURCE},
                start_in=root_func_keys,
            )
        )

        # Index surviving edges by (start, end) for merge-identity probes,
        # and Function callers by the legacy MATCH triple.
        surviving: dict[tuple[NodeKey, NodeKey], list[Any]] = {}
        for edge_key, edge in graph_edges.items():
            if edge_key in deleted_keys:
                continue
            if edge.type != "CALLS_EXTERNAL":
                continue
            surviving.setdefault((edge.start, edge.end), []).append(edge)
        callers: dict[tuple[Any, Any, Any], list[NodeKey]] = {}
        for key, node in graph_nodes.items():
            if "Function" not in node.labels:
                continue
            callers.setdefault(
                (
                    node.props.get("path"),
                    node.props.get("line_number"),
                    node.props.get("name"),
                ),
                [],
            ).append(key)

        written = 0
        for row in edges:
            end = external_key(row["detail"])
            for caller_key in callers.get(
                (row["path"], row["line"], row["caller_name"]), ()
            ):
                written += 1
                merge_props = {
                    "line_number": row["call_line"],
                    "call_col": row["call_col"],
                    "source": SCIP_CALL_SOURCE,
                }
                matched = any(
                    edge.props.get("line_number") == row["call_line"]
                    and edge.props.get("call_col") == row["call_col"]
                    and edge.props.get("source") == SCIP_CALL_SOURCE
                    for edge in surviving.get((caller_key, end), ())
                )
                if matched:
                    continue
                ops.append(
                    UpsertEdge(
                        calls_external_key(
                            caller_key,
                            end,
                            row["call_line"],
                            row["call_col"],
                            SCIP_CALL_SOURCE,
                        ),
                        "CALLS_EXTERNAL",
                        caller_key,
                        end,
                        merge_props,
                    )
                )

        return StageResult(
            ops=tuple(ops),
            meta={
                "external_scip": {
                    "symbols": len(nodes),
                    "call_sites": len(edges),
                    "skipped_ambiguous": skipped_ambiguous,
                    "skipped_noncall": skipped_noncall,
                    "written": written,
                }
            },
        )


__all__ = ["SCIP_CALL_SOURCE", "DeriveExternalScip"]
