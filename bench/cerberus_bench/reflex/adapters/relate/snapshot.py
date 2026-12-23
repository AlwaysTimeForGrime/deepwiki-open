"""Read and write Relate snapshot artifacts using the graph model."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any

from ..._neo4j import safe_cypher_ident
from ...model.graph.records import Edge, Node, NodeKey, node_key_of
from ...model.graph.revision import revision_from_nodes
from ...model.graph.snapshot import GraphSnapshot

# Writer-local join key stamped on each node at CREATE time so relationship
# rows resolve against exact storage identities instead of re-deriving a
# prop-level MERGE identity (which under-constrains nodes missing optional
# props such as ``occurrence_index`` or carrying an empty
# ``qualified_name``). The concrete property name is chosen per snapshot to
# be absent from every input node — an input that already carries
# ``__snapshot_ref__`` must not lose it — and removed from every node
# before publication.
_SNAP_REF = "__snapshot_ref__"


def _snap_ref_prop(nodes: Mapping[NodeKey, Node]) -> str:
    """A temporary join property name no input node already carries."""
    taken = {prop for node in nodes.values() for prop in node.props}
    name = _SNAP_REF
    suffix = 0
    while name in taken:
        suffix += 1
        name = f"{_SNAP_REF}_{suffix}"
    return name


def write_snapshot(snapshot: GraphSnapshot, db: Any) -> None:
    """Populate a fresh database with a materialized snapshot."""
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

    for sig, rows in by_labels.items():
        label = ":".join(f"`{safe_cypher_ident(part)}`" for part in sig)
        for i in range(0, len(rows), 500):
            db.execute(
                f"UNWIND $rows AS row CREATE (n:{label}) SET n += row",
                {"rows": rows[i : i + 500]},
            ).consume()
    for kind, rows in edge_batches.items():
        safe_kind = safe_cypher_ident(kind)
        for i in range(0, len(rows), 500):
            batch = rows[i : i + 500]
            # Each ``__snapshot_ref__`` identifies exactly one node, so every
            # row resolves to at most one start and one end. Returning the
            # resolved refs proves each row matched — an aggregate edge count
            # alone cannot distinguish a double match from a missing one.
            records = list(
                db.execute(
                    "UNWIND $rows AS row "
                    f"MATCH (a) WHERE a.`{snap_ref}` = row.a_ref "
                    f"MATCH (b) WHERE b.`{snap_ref}` = row.b_ref "
                    f"CREATE (a)-[r:`{safe_kind}`]->(b) SET r += row.props "
                    "RETURN row.a_ref AS ar, row.b_ref AS br",
                    {"rows": batch},
                )
            )
            expected = Counter((row["a_ref"], row["b_ref"]) for row in batch)
            resolved = Counter((rec["ar"], rec["br"]) for rec in records)
            if resolved != expected:
                raise ValueError(
                    f"publishing {kind} matched an unexpected number of endpoints"
                )
    db.execute(f"MATCH (n) REMOVE n.`{snap_ref}`").consume()


def read_snapshot(db: Any) -> GraphSnapshot:
    """Materialize a graph snapshot from a Relate connection/workspace."""
    nodes: dict[NodeKey, Node] = {}
    keys: dict[Any, NodeKey] = {}
    for row in db.execute(
        "MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
    ):
        key = node_key_of(row["labels"], row["props"])
        if key in nodes:
            raise ValueError(f"duplicate graph identity {key!r}")
        keys[row["id"]] = key
        nodes[key] = Node(frozenset(row["labels"]), row["props"])
    edges: dict[tuple[Any, ...], Edge] = {}
    counts: dict[tuple[str, NodeKey, NodeKey], int] = defaultdict(int)
    for row in db.execute(
        """
        MATCH (a)-[r]->(b)
        RETURN elementId(a) AS a, elementId(b) AS b,
               type(r) AS kind, properties(r) AS props
        """
    ):
        start, end = keys[row["a"]], keys[row["b"]]
        group = (row["kind"], start, end)
        number = counts[group]
        counts[group] += 1
        edges[(*group, number)] = Edge(row["kind"], start, end, row["props"])
    return GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=revision_from_nodes(nodes),
    )


def _snapshot_from_mapping(nodes: dict[NodeKey, Node], edges: dict[Any, Edge]) -> GraphSnapshot:
    return GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=revision_from_nodes(nodes),
    )


__all__ = ["read_snapshot", "write_snapshot"]
