"""Derive REFERENCES and REFERENCES_EXTERNAL edges from SCIP.

Graph-native port of ``references.main --write``. Rows come from the
shared provider-free ``reference_rows`` helper; this stage owns only the
graph writes:

- Both edge families are fully re-derived: every ``REFERENCES`` and
  ``REFERENCES_EXTERNAL`` edge whose caller is a ``Function`` under the
  active root is deleted first, so changed resolutions leave nothing
  stale. Other roots' edges are untouched.
- Internal merge identity is endpoints plus ``line_number``/``call_col``;
  a match gets ``confidence_label``/``resolution_tier``/``source``
  overwritten while a create carries all five props — exactly the legacy
  ``MERGE`` + ``SET`` split.
- External merge identity is endpoints plus ``line_number``/``call_col``
  (``source`` is *not* in the key); only ``source`` is stamped.
- Caller matching fans out over every ``Function`` node sharing
  ``(path, line_number, name)``; target matching requires
  ``(path, line_number, occurrence_index, name)`` plus the row's label;
  external matching requires ``qualified_name`` on an
  ``ExternalFunction``/``ExternalClass`` node — all prop matches like the
  legacy ``MATCH`` clauses, so duplicate nodes fan out identically.
"""

from __future__ import annotations

from typing import Any, override

from cerberus_bench.reflex.helpers.references import reference_rows
from cerberus_bench.reflex.indexcheck import require_consistent
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    Op,
    UpsertEdge,
)
from cerberus_bench.reflex.model.graph.records import EdgeKey, NodeKey
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

from ._support import references_external_key, references_key

_INTERNAL_STAMP = {
    "confidence_label": "EXTRACTED",
    "resolution_tier": 1,
    "source": "pyrefly-scip+ast",
}
_EXTERNAL_SOURCE = "pyrefly-scip-external"
_EXTERNAL_LABELS = frozenset({"ExternalFunction", "ExternalClass"})


class DeriveReferences(Stage):
    """Port of ``references.main --write`` as a graph-native stage."""

    manifest = StageManifest(
        name="references",
        needs=frozenset(
            {"seed", "scip_index", "external", "external_scip", "stubresolve"}
        ),
        produces=frozenset({"references"}),
        writes=frozenset(
            {
                WriteClaim.for_edge("REFERENCES"),
                WriteClaim.for_edge("REFERENCES_EXTERNAL"),
            }
        ),
        meta_keys=frozenset({"references"}),
    )

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        if context.scip is None:
            raise ValueError("references stage requires context.scip")
        index = context.scip
        require_consistent(index, "<scip-index>")
        root = context.root

        rows, ext_rows, skipped_unknown, skipped_external, skipped_ambiguous = (
            reference_rows(index, root)
        )

        graph_nodes = graph.nodes()
        graph_edges = graph.edges()

        root_prefix = root.as_posix() + "/"
        root_func_keys = frozenset(
            key
            for key, node in graph_nodes.items()
            if "Function" in node.labels
            and str(node.props.get("path") or "").startswith(root_prefix)
        )

        # Both families are root-scoped full re-derivations: every prior
        # edge from an in-root Function caller is deleted before merges.
        deleted_keys = {
            edge_key
            for edge_key, edge in graph_edges.items()
            if edge.type in ("REFERENCES", "REFERENCES_EXTERNAL")
            and edge.start in root_func_keys
        }

        # Surviving edges indexed by (start, end) for merge-identity probes.
        surviving: dict[tuple[NodeKey, NodeKey], list[tuple[EdgeKey, Any]]] = {}
        for edge_key, edge in graph_edges.items():
            if edge_key in deleted_keys:
                continue
            if edge.type not in ("REFERENCES", "REFERENCES_EXTERNAL"):
                continue
            surviving.setdefault((edge.start, edge.end), []).append(
                (edge_key, edge)
            )

        # Caller MATCH triple, destination prop tuple, and external
        # qualified-name lookup — all prop matches like the Cypher.
        callers: dict[tuple[Any, Any, Any], list[NodeKey]] = {}
        targets: dict[tuple[Any, Any, Any, Any], list[NodeKey]] = {}
        externals: dict[Any, list[NodeKey]] = {}
        for key, node in graph_nodes.items():
            props = node.props
            if "Function" in node.labels:
                callers.setdefault(
                    (
                        props.get("path"),
                        props.get("line_number"),
                        props.get("name"),
                    ),
                    [],
                ).append(key)
            targets.setdefault(
                (
                    props.get("path"),
                    props.get("line_number"),
                    props.get("occurrence_index"),
                    props.get("name"),
                ),
                [],
            ).append(key)
            qn = props.get("qualified_name")
            if qn is not None and node.labels & _EXTERNAL_LABELS:
                externals.setdefault(qn, []).append(key)

        ops: list[Op] = [
            DeleteEdges("REFERENCES", start_in=root_func_keys),
            DeleteEdges("REFERENCES_EXTERNAL", start_in=root_func_keys),
        ]

        written = 0
        for row in rows:
            a_matches = callers.get(
                (row["src_path"], row["src_line"], row["src_name"]), ()
            )
            b_matches = [
                key
                for key in targets.get(
                    (
                        row["dst_path"],
                        row["dst_line"],
                        row["dst_occ"],
                        row["dst_name"],
                    ),
                    (),
                )
                if row["dst_label"] in graph_nodes[key].labels
            ]
            for a in a_matches:
                for b in b_matches:
                    written += 1
                    ops.extend(
                        self._edge_ops(
                            surviving,
                            "REFERENCES",
                            a,
                            b,
                            row["ref_line"],
                            row["ref_col"],
                            _INTERNAL_STAMP,
                            references_key,
                        )
                    )

        external_written = 0
        for row in ext_rows:
            a_matches = callers.get(
                (row["src_path"], row["src_line"], row["src_name"]), ()
            )
            e_matches = externals.get(row["detail"], ())
            for a in a_matches:
                for e in e_matches:
                    external_written += 1
                    ops.extend(
                        self._edge_ops(
                            surviving,
                            "REFERENCES_EXTERNAL",
                            a,
                            e,
                            row["ref_line"],
                            row["ref_col"],
                            {"source": _EXTERNAL_SOURCE},
                            references_external_key,
                        )
                    )

        return StageResult(
            ops=tuple(ops),
            meta={
                "references": {
                    "internal_rows": len(rows),
                    "external_rows": len(ext_rows),
                    "written": written,
                    "external_written": external_written,
                    "skipped_unknown": skipped_unknown,
                    "skipped_external": skipped_external,
                    "skipped_ambiguous": skipped_ambiguous,
                }
            },
        )

    @staticmethod
    def _edge_ops(
        surviving: dict[tuple[NodeKey, NodeKey], list[tuple[EdgeKey, Any]]],
        edge_type: str,
        start: NodeKey,
        end: NodeKey,
        line: int,
        col: int | None,
        stamp: dict[str, Any],
        key_fn: Any,
    ) -> list[Op]:
        """MERGE-then-SET ops for one observation.

        A surviving edge with equal ``line_number``/``call_col`` is the
        merge match: stamp its props in place. Otherwise create the edge
        with merge props plus the stamp — the created edge carries every
        prop the legacy ``SET`` would write.
        """
        matched_key = None
        for edge_key, edge in surviving.get((start, end), ()):
            if (
                edge.type == edge_type
                and edge.props.get("line_number") == line
                and edge.props.get("call_col") == col
            ):
                matched_key = edge_key
                break
        if matched_key is not None:
            return [UpsertEdge(matched_key, edge_type, start, end, stamp)]
        return [
            UpsertEdge(
                key_fn(start, end, line, col),
                edge_type,
                start,
                end,
                {
                    "line_number": line,
                    **({"call_col": col} if col is not None else {}),
                    **stamp,
                },
            )
        ]


__all__ = ["DeriveReferences"]
