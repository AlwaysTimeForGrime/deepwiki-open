"""Derive stub-resolved ExternalFunction/ExternalClass signature props.

Graph-native port of ``stubresolve.main --write``. Symbol collection and
stub-file resolution come from the shared provider-free ``helpers.stubresolve``
helpers; this stage owns only the graph writes:

- ``ExternalFunction`` nodes merge on ``qualified_name``;
  ``ExternalClass`` nodes merge on bare ``name`` — the legacy
  ``external_class_identity`` convention that enriches LSP-created class
  nodes in place. The bare-name key is deliberate but lossy: two distinct
  external classes sharing a name (``a.Widget`` vs ``b.Widget``) collapse
  onto one node, matching legacy behavior — qualified-name identity for
  classes is a known limitation, not a stage bug.
- The legacy ``SET`` clause writes all sixteen props unconditionally,
  so absent/``None`` values *remove* properties. ``UpsertNode`` carries
  the non-null values and ``RemoveProp`` replicates the null-clearing —
  required for rerun parity when a signature prop disappears.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any, override

from cerberus_bench.reflex.helpers.stubresolve import (
    collect_parsed_symbols,
    default_roots,
    resolve_stub_nodes,
)
from cerberus_bench.reflex.indexcheck import require_consistent
from cerberus_bench.reflex.model.graph.changes import (
    Op,
    RemoveProp,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import external_key
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

# Legacy ``SET`` clause order — every prop is written, nulls included.
SET_PROPS = (
    "name",
    "module",
    "lang",
    "qualified_name",
    "dist",
    "version",
    "stub_path",
    "params",
    "arity",
    "n_defaults",
    "kwonly",
    "vararg",
    "varkw",
    "posonly",
    "returns",
    "bases",
)


class DeriveStubResolve(Stage):
    """Port of ``stubresolve.main --write`` as a graph-native stage."""

    manifest = StageManifest(
        name="stubresolve",
        needs=frozenset({"seed", "scip_index"}),
        produces=frozenset({"stubresolve"}),
        writes=frozenset(
            {
                WriteClaim.for_node("ExternalFunction"),
                WriteClaim.for_node("ExternalClass"),
            }
        ),
        meta_keys=frozenset({"stubresolve"}),
    )

    def __init__(
        self,
        roots: Sequence[tuple[Path, bool]] | None = None,
    ) -> None:
        self._roots = roots

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        if context.scip is None:
            raise ValueError("stubresolve stage requires context.scip")
        index = context.scip
        require_consistent(index, "<scip-index>")
        root = context.root
        roots = (
            list(self._roots)
            if self._roots is not None
            else default_roots(root)
        )

        parsed = collect_parsed_symbols(index)
        nodes, misses = resolve_stub_nodes(parsed, roots)

        graph_nodes = graph.nodes()

        ops: list[Op] = []
        for row in nodes.values():
            label = str(row["label"])
            if label == "ExternalFunction":
                key = external_key(str(row["qualified_name"]))
            else:
                # ExternalClass identity is the bare name so LSP-created
                # class nodes are enriched rather than duplicated.
                key = ("ExternalClass", str(row["name"]))
            existing = graph_nodes.get(key)
            upsert: dict[str, Any] = {}
            for prop in SET_PROPS:
                value = row.get(prop)
                if value is not None:
                    upsert[prop] = value
            ops.append(UpsertNode(key, frozenset({label}), upsert))
            for prop in SET_PROPS:
                if row.get(prop) is None and (
                    existing is not None and prop in existing.props
                ):
                    ops.append(RemoveProp(key, prop))

        by_label: dict[str, int] = defaultdict(int)
        for row in nodes.values():
            by_label[str(row["label"])] += 1
        return StageResult(
            ops=tuple(ops),
            meta={
                "stubresolve": {
                    "parsed": len(parsed),
                    "resolved": len(nodes),
                    "by_label": dict(by_label),
                    "misses": misses,
                    "miss_total": sum(misses.values()),
                }
            },
        )


__all__ = ["SET_PROPS", "DeriveStubResolve"]
