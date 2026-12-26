"""Stream a quiescent Neo4j graph into Reflex's logical snapshot format."""

from collections import defaultdict
from collections.abc import Mapping

from ...model.graph.records import (
    Edge, EdgeKey, Node, NodeKey, PropertyValue, is_property_value, node_key_of,
)
from ...model.graph.revision import revision_from_nodes
from ...model.graph.snapshot import GraphSnapshot
from ...ports.graph.reader import GraphReader
from ..snapshot_reader import SnapshotReader
from .driver import Neo4jDriver
from .tx import _RawTx

_NODES = "MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
_EDGES = (
    "MATCH (a)-[r]->(b) "
    "RETURN elementId(a) AS a, elementId(b) AS b, type(r) AS kind, properties(r) AS props"
)
_SYMBOL_LABELS = frozenset({"Function", "Class", "Variable"})


def _validate_props(raw: object, *, entity: str) -> dict[str, PropertyValue]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{entity} properties must be a mapping")
    props: dict[str, PropertyValue] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            raise ValueError(f"{entity} property key must be a string: {key!r}")
        if value is None:
            continue
        if not is_property_value(value):
            raise ValueError(f"{entity} property {key!r} has an invalid {type(value).__name__} value")
        props[key] = value
    return props


def _validate_identity_coords(labels: frozenset[str], props: Mapping[str, PropertyValue]) -> None:
    if labels & _SYMBOL_LABELS:
        for field in ("line_number", "occurrence_index"):
            if field in props and type(props[field]) is not int:
                raise ValueError(f"{field} must be an integer identity coordinate")
    if "Chunk" in labels and type(props.get("chunk_index")) is not int:
        raise ValueError("chunk_index must be an integer identity coordinate")
    for label, field in (("ReflexRevision", "revision"), ("ReflexEvidence", "id")):
        if label in labels:
            value = props.get(field)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{label}.{field} must be a non-empty string")


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _read_snapshot_from_tx(tx: _RawTx) -> GraphSnapshot:
    nodes: dict[NodeKey, Node] = {}
    ids: dict[str, NodeKey] = {}
    seen_revision = False
    for row in tx.run(_NODES):
        identifier = _text(row["id"], "node elementId")
        raw_labels = row["labels"]
        if not isinstance(raw_labels, list):
            raise ValueError(f"node {identifier!r} labels must be a list")
        labels = frozenset(_text(label, "node label") for label in raw_labels)
        props = _validate_props(row["props"], entity=f"node {identifier!r}")
        if "ReflexRevision" in labels:
            if seen_revision:
                raise ValueError("multiple ReflexRevision stamps in Neo4j snapshot")
            seen_revision = True
        try:
            _validate_identity_coords(labels, props)
            key = node_key_of(labels, props)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"node {identifier!r}: {error}") from error
        if key in nodes:
            raise ValueError(f"duplicate NodeKey {key!r} at node {identifier!r}")
        if identifier in ids:
            raise ValueError(f"duplicate node elementId {identifier!r}")
        nodes[key] = Node(labels, props)
        ids[identifier] = key

    edges: dict[EdgeKey, Edge] = {}
    ordinals: defaultdict[tuple[str, NodeKey, NodeKey], int] = defaultdict(int)
    for row in tx.run(_EDGES):
        start_id = _text(row["a"], "relationship start endpoint")
        end_id = _text(row["b"], "relationship end endpoint")
        kind = _text(row["kind"], "relationship type")
        try:
            start, end = ids[start_id], ids[end_id]
        except KeyError as error:
            raise ValueError(f"{kind} relationship endpoint {error.args[0]!r} was not scanned") from error
        triple = (kind, start, end)
        ordinal = ordinals[triple]
        ordinals[triple] += 1
        props = _validate_props(
            row["props"], entity=f"{kind} relationship {start_id!r} -> {end_id!r} #{ordinal}"
        )
        edges[(*triple, ordinal)] = Edge(kind, start, end, props)
    return GraphSnapshot(nodes=nodes, edges=edges, base_revision=revision_from_nodes(nodes))


def read_snapshot(driver: Neo4jDriver, *, database: str | None = None) -> GraphSnapshot:
    """Read both scans in one transaction. The source must have no active writers."""
    return driver._run_read_stream(_read_snapshot_from_tx, database=database)


def snapshot_reader(driver: Neo4jDriver, *, database: str | None = None) -> GraphReader:
    """Load one snapshot and expose a stable GraphReader over its records."""
    return SnapshotReader(read_snapshot(driver, database=database))


__all__ = ["read_snapshot", "snapshot_reader"]
