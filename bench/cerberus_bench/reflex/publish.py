"""Publish a GraphView to a fresh Relate database, and read graphs back.

``publish_view`` materializes the view and emits CREATE/MATCH statements —
node ``CREATE``s grouped by label set with ``SET n += row.props``, then one
``MATCH ... CREATE`` per edge against the endpoint identity properties.
Writes go to a sibling temp file that is atomically renamed into place, so
a failure mid-publish never leaves a partial graph at the target path.

``normalize_view`` / ``normalize_db`` produce the same canonical form from
either backing so parity checks compare semantic content, not storage ids.
"""

from __future__ import annotations

import os
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping

import relate

from .view import Edge, GraphView, Node, NodeKey, node_key_of

# Canonical comparison form: (sorted node tuples, sorted edge tuples).
Normalized = tuple[tuple[tuple[object, ...], ...], tuple[tuple[object, ...], ...]]


def _node_identity(node: Node) -> dict[str, Any]:
    """The same identities used by the stage MERGEs."""

    props = node.props
    if "ExternalFunction" in node.labels:
        ident = (
            {"qualified_name": props["qualified_name"]}
            if props.get("qualified_name")
            else {"name": props["name"]}
        )
    elif "File" in node.labels or "Repository" in node.labels:
        ident = {"path": props.get("path")}
    elif "Chunk" in node.labels:
        ident = {"path": props["path"], "chunk_index": props["chunk_index"]}
    elif "ReflexRevision" in node.labels:
        ident = {"revision": props["revision"]}
    elif "ReflexEvidence" in node.labels:
        ident = {"id": props["id"]}
    else:
        ident = {
            "name": props.get("name"),
            "path": props.get("path"),
            "line_number": props.get("line_number"),
            "occurrence_index": props.get("occurrence_index"),
        }
    return {key: value for key, value in ident.items() if value is not None}


def _node_pattern(alias: str, labels: tuple[str, ...], keys: tuple[str, ...]) -> str:
    labels_pattern = "".join(f":`{label}`" for label in labels)
    body = ", ".join(f"{key}: row.{alias}.{key}" for key in keys)
    return f"({alias}{labels_pattern} {{{body}}})"


def write_view(view: GraphView, db: Any) -> None:
    """Populate a fresh database with a materialized view."""
    nodes, edges = view.materialize()

    # Group node CREATEs by label signature; labels cannot be parameterized.
    by_labels: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for node in nodes.values():
        sig = tuple(sorted(node.labels))
        by_labels.setdefault(sig, []).append(dict(node.props))

    # Endpoint lookup props come from the materialized nodes so keys and
    # props can never disagree.
    edge_batches = defaultdict(list)
    for edge in edges.values():
        start = nodes.get(edge.start)
        end = nodes.get(edge.end)
        if start is None or end is None:
            raise ValueError(f"edge {edge.type} references missing node")
        a, b = _node_identity(start), _node_identity(end)
        group = (edge.type, tuple(sorted(start.labels)), tuple(a),
                 tuple(sorted(end.labels)), tuple(b))
        edge_batches[group].append({
            "a": a, "b": b, "props": {k: v for k, v in edge.props.items() if v is not None},
        })

    for sig, rows in by_labels.items():
        label = ":".join(f"`{part}`" for part in sig)
        for i in range(0, len(rows), 500):
            db.execute(
                f"UNWIND $rows AS row CREATE (n:{label}) SET n += row",
                {"rows": rows[i : i + 500]},
            ).consume()
    for (kind, a_labels, a_keys, b_labels, b_keys), rows in edge_batches.items():
        matches = f"{_node_pattern('a', a_labels, a_keys)}, {_node_pattern('b', b_labels, b_keys)}"
        where = [
            f"{alias}.qualified_name IS NULL"
            for alias, labels, keys in (("a", a_labels, a_keys), ("b", b_labels, b_keys))
            if "ExternalFunction" in labels and "qualified_name" not in keys
        ]
        filter_clause = "WHERE " + " AND ".join(where) if where else ""
        for i in range(0, len(rows), 500):
            batch = rows[i : i + 500]
            records = list(db.execute(
                f"UNWIND $rows AS row MATCH {matches} {filter_clause} "
                f"CREATE (a)-[r:`{kind}`]->(b) SET r += row.props RETURN count(r) AS written",
                {"rows": batch},
            ))
            if len(records) != 1 or records[0]["written"] != len(batch):
                raise ValueError(f"publishing {kind} matched an unexpected number of endpoints")


def publish_view(view: GraphView, target: Path | str) -> Path:
    """Publish a complete .rl file through a unique temporary sibling."""
    target = Path(target)
    if target.suffix != ".rl":
        raise ValueError("publication requires a .rl target")
    # The temp sibling must end in .rl — relate treats other extensions as
    # a database directory rather than a single-file store.
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        tmp = Path(directory) / "graph.rl"
        db = relate.connect(str(tmp))
        try:
            write_view(view, db)
        finally:
            db.close()
        os.replace(tmp, target)
    return target


def read_view(db: Any) -> GraphView:
    """Snapshot a Cypher workspace, preserving parallel relationships."""
    nodes = {}
    keys = {}
    for row in db.execute(
        "MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
    ):
        key = node_key_of(row["labels"], row["props"])
        if key in nodes:
            raise ValueError(f"duplicate graph identity {key!r}")
        keys[row["id"]] = key
        nodes[key] = Node(frozenset(row["labels"]), row["props"])
    edges = {}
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
    return GraphView.from_records(nodes, edges)


# --- normalization -----------------------------------------------------------


def _canon_value(value: Any) -> tuple[Any, ...]:
    """Type-tagged property value with deterministic total ordering."""
    if value is None:
        return ("null",)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        return ("int", value)
    if isinstance(value, float):
        return ("float", repr(value))
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, Mapping):
        return (
            "map",
            tuple(sorted((str(key), _canon_value(item)) for key, item in value.items())),
        )
    if isinstance(value, (list, tuple)):
        return ("sequence", tuple(_canon_value(item) for item in value))
    return (type(value).__name__, repr(value))


def _canon_props(props: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    return tuple(sorted((k, _canon_value(v)) for k, v in props.items() if v is not None))


def normalize_view(view: GraphView) -> Normalized:
    """Canonical (nodes, edges) tuples from a GraphView."""
    nodes, edges = view.materialize()
    n_out = tuple(
        sorted(
            (tuple(sorted(n.labels)), _canon_props(n.props))
            for n in nodes.values()
        )
    )
    e_out = tuple(
        sorted(
            (
                e.type,
                node_key_of(nodes[e.start].labels, nodes[e.start].props),
                node_key_of(nodes[e.end].labels, nodes[e.end].props),
                _canon_props(e.props),
            )
            for e in edges.values()
        )
    )
    return n_out, e_out


def normalize_db(db: Any) -> Normalized:
    """Canonical (nodes, edges) tuples from a relate database handle."""
    n_out = []
    for row in db.execute(
        "MATCH (n) RETURN labels(n) AS labels, properties(n) AS props"
    ):
        n_out.append(
            (tuple(sorted(row["labels"])), _canon_props(row["props"]))
        )
    e_out = []
    for row in db.execute(
        """
        MATCH (a)-[r]->(b)
        RETURN labels(a) AS al, properties(a) AS ap,
               type(r) AS t, properties(r) AS rp,
               labels(b) AS bl, properties(b) AS bp
        """
    ):
        e_out.append(
            (
                row["t"],
                node_key_of(row["al"], row["ap"]),
                node_key_of(row["bl"], row["bp"]),
                _canon_props(row["rp"]),
            )
        )
    return tuple(sorted(n_out)), tuple(sorted(e_out))
