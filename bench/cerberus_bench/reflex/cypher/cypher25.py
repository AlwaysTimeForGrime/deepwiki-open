"""cypher25 snapshot statement emission.

Builds the parameterized statements that publish a ``GraphSnapshot`` into
an empty database. Statements are data only — query text plus bound
parameters — and are never executed here; ``adapters.relate.snapshot``
runs them and enforces the per-row resolution checks declared on edge
batches.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from ..model.graph.records import Node, NodeKey
from ..model.graph.snapshot import GraphSnapshot
from .idents import safe_cypher_ident
from .statement import CompiledStatement

# Writer-local join key stamped on each node at CREATE time so relationship
# rows resolve against exact storage identities instead of re-deriving a
# prop-level MERGE identity (which under-constrains nodes missing optional
# props such as ``occurrence_index`` or carrying an empty
# ``qualified_name``). The concrete property name is chosen per snapshot to
# be absent from every input node — an input that already carries
# ``__snapshot_ref__`` must not lose it — and removed from every node
# before publication.
_SNAP_REF = "__snapshot_ref__"

_BATCH = 500


def _snap_ref_prop(nodes: Mapping[NodeKey, Node]) -> str:
    """A temporary join property name no input node already carries."""
    taken = {prop for node in nodes.values() for prop in node.props}
    name = _SNAP_REF
    suffix = 0
    while name in taken:
        suffix += 1
        name = f"{_SNAP_REF}_{suffix}"
    return name


def emit_snapshot_cypher25(
    snapshot: GraphSnapshot,
) -> tuple[CompiledStatement, ...]:
    """Emit the cypher25 statement sequence for one snapshot publication."""
    nodes = dict(snapshot.nodes)
    edges = dict(snapshot.edges)

    snap_ref = _snap_ref_prop(nodes)
    ref_of = {key: index for index, key in enumerate(nodes)}

    by_labels: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for key, node in nodes.items():
        sig = tuple(sorted(node.labels))
        row = dict(node.props)
        row[snap_ref] = ref_of[key]
        by_labels.setdefault(sig, []).append(row)

    edge_batches: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in edges.values():
        if edge.start not in nodes or edge.end not in nodes:
            raise ValueError(f"edge {edge.type} references missing node")
        edge_batches[edge.type].append(
            {
                "a_ref": ref_of[edge.start],
                "b_ref": ref_of[edge.end],
                "props": {k: v for k, v in edge.props.items() if v is not None},
            }
        )

    statements: list[CompiledStatement] = []
    for sig, rows in by_labels.items():
        label = ":".join(f"`{safe_cypher_ident(part)}`" for part in sig)
        for i in range(0, len(rows), _BATCH):
            statements.append(
                CompiledStatement(
                    f"UNWIND $rows AS row CREATE (n:{label}) SET n += row",
                    {"rows": rows[i : i + _BATCH]},
                )
            )
    for kind, rows in edge_batches.items():
        safe_kind = safe_cypher_ident(kind)
        for i in range(0, len(rows), _BATCH):
            batch = rows[i : i + _BATCH]
            # Each ``__snapshot_ref__`` identifies exactly one node, so every
            # row resolves to at most one start and one end. Returning the
            # resolved refs proves each row matched — an aggregate edge count
            # alone cannot distinguish a double match from a missing one.
            statements.append(
                CompiledStatement(
                    "UNWIND $rows AS row "
                    f"MATCH (a) WHERE a.`{snap_ref}` = row.a_ref "
                    f"MATCH (b) WHERE b.`{snap_ref}` = row.b_ref "
                    f"CREATE (a)-[r:`{safe_kind}`]->(b) SET r += row.props "
                    "RETURN row.a_ref AS ar, row.b_ref AS br",
                    {"rows": batch},
                    verify=(
                        kind,
                        tuple((row["a_ref"], row["b_ref"]) for row in batch),
                    ),
                )
            )
    statements.append(
        CompiledStatement(f"MATCH (n) REMOVE n.`{snap_ref}`", {})
    )
    return tuple(statements)


__all__ = ["emit_snapshot_cypher25"]
