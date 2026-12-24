"""cypher25 snapshot statement emission.

Builds the parameterized statements that publish a ``GraphSnapshot`` into
an empty database. Statements are data only — query text plus bound
parameters — and are never executed here; ``adapters.relate.snapshot``
runs them and enforces the per-row resolution checks declared on edge
batches.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any, TypedDict, assert_never

from ..model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    Op,
    PropertyValue,
    RemoveProp,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from ..model.graph.records import EdgeKey, NodeKey, Node
from ..model.graph.snapshot import GraphSnapshot
from ..ports.cypher.capabilities import UNWIND_BATCHING, CypherCapabilities
from .idents import safe_cypher_ident
from .statement import CompiledStatement, EdgeIdentityCheck, SnapshotVerify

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
                    verify=SnapshotVerify(
                        kind=kind,
                        expected_pairs=tuple(
                            (row["a_ref"], row["b_ref"]) for row in batch
                        ),
                    ),
                )
            )
    statements.append(
        CompiledStatement(f"MATCH (n) REMOVE n.`{snap_ref}`", {})
    )
    return tuple(statements)


# Incremental op batches stamp exact graph identities as properties so each
# write resolves the same record GraphView would. The names are reserved for
# the batch; user properties that collide are rejected rather than allowed to
# overwrite the identity stamp.
_NODE_KEY_PROP = "__node_key__"
_EDGE_KEY_PROP = "__edge_key__"


class _NodeKeyPayload(TypedDict):
    node_key: str


class _NodePayload(TypedDict):
    node_key: str
    props: dict[str, PropertyValue]


class _EdgePayload(TypedDict):
    start_key: str
    end_key: str
    edge_key: str


class _EdgeWritePayload(_EdgePayload):
    props: dict[str, PropertyValue]


class _SetPropPayload(TypedDict):
    node_key: str
    value: PropertyValue


def _key_json(key: NodeKey | EdgeKey) -> str:
    """Serialize a graph key to the exact string stored as an identity prop."""
    return json.dumps(key, ensure_ascii=False, separators=(",", ":"))


def _check_reserved_props(ops: tuple[Op, ...]) -> None:
    for op in ops:
        if isinstance(op, (UpsertNode, UpsertEdge, DeleteEdges)):
            names = op.props.keys()
        elif isinstance(op, (SetProp, RemoveProp)):
            names = (op.prop,)
        else:
            continue
        for name in names:
            if name in (_NODE_KEY_PROP, _EDGE_KEY_PROP):
                raise ValueError(
                    f"property name {name!r} is reserved for incremental graph identity"
                )


def _upsert_node_statement(
    op: UpsertNode, *, node_prop: str = _NODE_KEY_PROP
) -> CompiledStatement:
    set_items = ["n += $props"]
    if op.labels:
        set_items.append(
            "n:" + ":".join(f"`{safe_cypher_ident(label)}`" for label in sorted(op.labels))
        )
    set_items.append(f"n.`{node_prop}` = $node_key")
    params: _NodePayload = {
        "node_key": _key_json(op.key),
        "props": dict(op.props),
    }
    return CompiledStatement(
        f"MERGE (n {{`{node_prop}`: $node_key}}) SET " + ", ".join(set_items),
        params,
    )


def _upsert_node_batch(
    ops: list[UpsertNode], *, node_prop: str = _NODE_KEY_PROP
) -> CompiledStatement:
    labels = ops[0].labels
    set_items = ["n += row.props"]
    if labels:
        set_items.append(
            "n:" + ":".join(f"`{safe_cypher_ident(label)}`" for label in sorted(labels))
        )
    set_items.append(f"n.`{node_prop}` = row.node_key")
    rows: list[_NodePayload] = [
        {"node_key": _key_json(op.key), "props": dict(op.props)} for op in ops
    ]
    return CompiledStatement(
        "UNWIND $rows AS row "
        f"MERGE (n {{`{node_prop}`: row.node_key}}) SET "
        + ", ".join(set_items),
        {"rows": rows},
    )


def _delete_node_statement(op: DeleteNode, *, node_prop: str = _NODE_KEY_PROP) -> CompiledStatement:
    params: _NodeKeyPayload = {"node_key": _key_json(op.key)}
    return CompiledStatement(
        f"MATCH (n {{`{node_prop}`: $node_key}}) DETACH DELETE n",
        params,
    )


def _delete_node_batch(
    ops: list[DeleteNode], *, node_prop: str = _NODE_KEY_PROP
) -> CompiledStatement:
    rows: list[_NodeKeyPayload] = [{"node_key": _key_json(op.key)} for op in ops]
    return CompiledStatement(
        "UNWIND $rows AS row "
        f"MATCH (n {{`{node_prop}`: row.node_key}}) DETACH DELETE n",
        {"rows": rows},
    )


def _upsert_edge_statements(
    op: UpsertEdge, *, node_prop: str = _NODE_KEY_PROP, edge_prop: str = _EDGE_KEY_PROP
) -> tuple[CompiledStatement, CompiledStatement]:
    edge_key = _key_json(op.key)
    start_key = _key_json(op.start)
    end_key = _key_json(op.end)
    guard_params: _EdgePayload = {
        "start_key": start_key,
        "end_key": end_key,
        "edge_key": edge_key,
    }
    guard = CompiledStatement(
        f"MATCH (a {{`{node_prop}`: $start_key}}) "
        f"MATCH (b {{`{node_prop}`: $end_key}}) "
        f"OPTIONAL MATCH (x)-[r]->(y) WHERE r.`{edge_prop}` = $edge_key "
        f"RETURN a.`{node_prop}` AS node_start, b.`{node_prop}` AS node_end, "
        f"x.`{node_prop}` AS edge_start, y.`{node_prop}` AS edge_end, "
        f"type(r) AS kind, r.`{edge_prop}` AS edge_key",
        guard_params,
        check=EdgeIdentityCheck(start=start_key, end=end_key, type=op.type),
        mutates=False,
    )
    write_params: _EdgeWritePayload = {
        "start_key": start_key,
        "end_key": end_key,
        "edge_key": edge_key,
        "props": dict(op.props),
    }
    write = CompiledStatement(
        f"MATCH (a {{`{node_prop}`: $start_key}}) "
        f"MATCH (b {{`{node_prop}`: $end_key}}) "
        f"MERGE (a)-[r:`{safe_cypher_ident(op.type)}` {{`{edge_prop}`: $edge_key}}]->(b) "
        f"SET r += $props, r.`{edge_prop}` = $edge_key "
        f"RETURN r.`{edge_prop}` AS edge_key",
        write_params,
    )
    return guard, write


def _set_prop_statement(op: SetProp, *, node_prop: str = _NODE_KEY_PROP) -> CompiledStatement:
    params: _SetPropPayload = {
        "node_key": _key_json(op.node),
        "value": op.value,
    }
    return CompiledStatement(
        f"MATCH (n {{`{node_prop}`: $node_key}}) SET n.`{op.prop}` = $value",
        params,
    )


def _remove_prop_statement(op: RemoveProp, *, node_prop: str = _NODE_KEY_PROP) -> CompiledStatement:
    params: _NodeKeyPayload = {"node_key": _key_json(op.node)}
    return CompiledStatement(
        f"MATCH (n {{`{node_prop}`: $node_key}}) REMOVE n.`{op.prop}`",
        params,
    )


def _delete_edges_statement(
    op: DeleteEdges, *, node_prop: str = _NODE_KEY_PROP
) -> CompiledStatement:
    conditions: list[str] = []
    params: dict[str, PropertyValue] = {}
    for index, (name, value) in enumerate(sorted(op.props.items())):
        param = f"p{index}"
        params[param] = value
        conditions.append(f"r.`{name}` = ${param}")
    if op.start_in is not None:
        if not op.start_in:
            conditions.append("false")
        else:
            parts = []
            for index, key in enumerate(sorted(op.start_in)):
                param = f"s{index}"
                params[param] = _key_json(key)
                parts.append(f"a.`{node_prop}` = ${param}")
            conditions.append("(" + " OR ".join(parts) + ")")
    if op.end_in is not None:
        if not op.end_in:
            conditions.append("false")
        else:
            parts = []
            for index, key in enumerate(sorted(op.end_in)):
                param = f"e{index}"
                params[param] = _key_json(key)
                parts.append(f"b.`{node_prop}` = ${param}")
            conditions.append("(" + " OR ".join(parts) + ")")
    where = "" if not conditions else " WHERE " + " AND ".join(conditions)
    return CompiledStatement(
        f"MATCH (a)-[r:`{safe_cypher_ident(op.edge_type)}`]->(b){where} DELETE r",
        params,
    )


def _emit_single_op(
    op: Op, *, node_prop: str, edge_prop: str
) -> tuple[CompiledStatement, ...]:
    if isinstance(op, UpsertNode):
        return (_upsert_node_statement(op, node_prop=node_prop),)
    if isinstance(op, DeleteNode):
        return (_delete_node_statement(op, node_prop=node_prop),)
    if isinstance(op, UpsertEdge):
        return _upsert_edge_statements(op, node_prop=node_prop, edge_prop=edge_prop)
    if isinstance(op, SetProp):
        return (_set_prop_statement(op, node_prop=node_prop),)
    if isinstance(op, RemoveProp):
        return (_remove_prop_statement(op, node_prop=node_prop),)
    if isinstance(op, DeleteEdges):
        return (_delete_edges_statement(op, node_prop=node_prop),)
    assert_never(op)


def emit_ops_cypher25(
    ops: Iterable[Op], capabilities: CypherCapabilities
) -> tuple[CompiledStatement, ...]:
    """Emit ordered incremental statements for one op batch (cypher25)."""
    items = tuple(ops)
    _check_reserved_props(items)
    node_prop = _NODE_KEY_PROP
    edge_prop = _EDGE_KEY_PROP
    use_unwind = capabilities.provides(UNWIND_BATCHING)
    statements: list[CompiledStatement] = []
    index = 0
    while index < len(items):
        op = items[index]
        if use_unwind and isinstance(op, UpsertNode):
            run: list[UpsertNode] = [op]
            end = index + 1
            while end < len(items):
                candidate = items[end]
                if not isinstance(candidate, UpsertNode) or candidate.labels != op.labels:
                    break
                run.append(candidate)
                end += 1
            keys = [item.key for item in run]
            if len(run) > 1 and len(set(keys)) == len(keys):
                statements.append(_upsert_node_batch(run, node_prop=node_prop))
            else:
                statements.extend(
                    _upsert_node_statement(item, node_prop=node_prop) for item in run
                )
            index = end
            continue
        if use_unwind and isinstance(op, DeleteNode):
            run_nodes: list[DeleteNode] = [op]
            end = index + 1
            while end < len(items):
                candidate = items[end]
                if not isinstance(candidate, DeleteNode):
                    break
                run_nodes.append(candidate)
                end += 1
            if len(run_nodes) > 1:
                statements.append(_delete_node_batch(run_nodes, node_prop=node_prop))
            else:
                statements.append(_delete_node_statement(op, node_prop=node_prop))
            index = end
            continue
        statements.extend(
            _emit_single_op(op, node_prop=node_prop, edge_prop=edge_prop)
        )
        index += 1
    return tuple(statements)


__all__ = ["emit_ops_cypher25", "emit_snapshot_cypher25"]
