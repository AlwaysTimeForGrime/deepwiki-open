"""Resolve external calls through an injected LSP client factory."""

from __future__ import annotations

from collections.abc import Callable
from typing import override

from cerberus_bench.reflex import external as external_mod
from cerberus_bench.reflex.model.graph.changes import DeleteEdges, Op, UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import external_key
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.lsp import LspClient
from cerberus_bench.reflex.ports.pipeline.stage import Stage

from ._support import calls_external_key, funcs_by_path_line, function_rows


class ResolveExternalCalls(Stage):
    manifest = StageManifest(
        name="external",
        needs=frozenset({"seed"}),
        produces=frozenset({"external"}),
        writes=frozenset(
            {
                WriteClaim.for_node("ExternalFunction"),
                WriteClaim.for_edge("CALLS_EXTERNAL"),
            }
        ),
        meta_keys=frozenset({"external"}),
    )

    def __init__(
        self,
        lsp_factory: Callable[[], LspClient] | None = None,
    ) -> None:
        self._lsp_factory = lsp_factory

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        if self._lsp_factory is None:
            raise ValueError("external stage requires an injected lsp_factory")
        funcs = function_rows(graph, context.root)
        lsp = self._lsp_factory()
        try:
            result = external_mod.harvest(lsp, funcs, context.root)
        finally:
            close = getattr(lsp, "close", None)
            if callable(close):
                close()

        project_prefix = context.root.as_posix().rstrip("/") + "/"
        funcs_by_loc = funcs_by_path_line(graph, project_prefix)
        ops: list[Op] = []

        queried_keys = frozenset(
            key
            for q in result.queried
            for key, _node in funcs_by_loc.get((q["path"], q["line"]), ())
        )
        ops.append(
            DeleteEdges(
                "CALLS_EXTERNAL",
                props={"source": external_mod.LSP_CALL_SOURCE},
                start_in=queried_keys,
            )
        )
        for row in result.external.values():
            detail = row["detail"]
            ops.append(
                UpsertNode(
                    external_key(detail),
                    frozenset({"ExternalFunction"}),
                    {
                        "qualified_name": detail,
                        "name": row["name"],
                        "uri": row["uri"],
                        "module": detail,
                        "lang": "python",
                    },
                )
            )
        for edge in result.edges:
            end = external_key(edge["detail"])
            for key, _node in funcs_by_loc.get((edge["path"], edge["line"]), ()):
                props = {
                    "line_number": edge["call_line"],
                    "call_col": edge["call_col"],
                    "source": external_mod.LSP_CALL_SOURCE,
                }
                props = {k: v for k, v in props.items() if v is not None}
                ops.append(
                    UpsertEdge(
                        calls_external_key(
                            key,
                            end,
                            edge["call_line"],
                            edge["call_col"],
                            external_mod.LSP_CALL_SOURCE,
                        ),
                        "CALLS_EXTERNAL",
                        key,
                        end,
                        props,
                    )
                )
        return StageResult(
            ops=tuple(ops),
            meta={
                "external": {
                    "symbols": len(result.external),
                    "edges": len(result.edges),
                    "queried": len(result.queried),
                    "failed": result.failed,
                    "failed_funcs": result.failed_funcs,
                }
            },
        )
