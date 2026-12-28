"""Read-only Cypher queries and scene projections over a verified snapshot."""

from collections.abc import Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import relate

from ...model.graph.identity import encode_node_key
from ...model.graph.records import NodeKey, node_key_of
from ...model.graph.snapshot import SnapshotRef

_RESPONSE_BYTES = 1024 * 1024
_CELL_BYTES = 64 * 1024
_STATEMENT_TIMEOUT = 10.0
type EdgeTriple = tuple[str, str, str]


def encode_response(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _edge(s: str, t: str, kind: str) -> dict[str, str]:
    return {"s": s, "t": t, "type": kind}


class CypherQueryError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@contextmanager
def verified_connection(reference: SnapshotRef) -> Iterator[relate.Connection]:
    with ExitStack() as resources:
        directory = resources.enter_context(TemporaryDirectory())
        path = Path(directory) / "verified.rl"
        digest = hashlib.sha256()
        with Path(reference.target.path).open("rb") as source, path.open("wb") as copy:
            while chunk := source.read(1024 * 1024):
                copy.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != reference.artifact_id:
            raise ValueError("snapshot changed before opening Cypher backend")
        connection = relate.connect(str(path), read_only=True, create="must_exist")
        resources.callback(connection.close)
        connection.statement_timeout = _STATEMENT_TIMEOUT
        yield connection


class SnapshotCypher:
    """Own the temporary copy and its thread-affine native connection."""

    def __init__(self, reference: SnapshotRef) -> None:
        with ExitStack() as resources:
            self._connection = resources.enter_context(verified_connection(reference))
            self._nodes = {
                row["id"]: encode_node_key(node_key_of(row["labels"], row["props"]))
                for row in self._connection.execute(
                    "MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
                )
            }
            self._edges: dict[str, EdgeTriple] = {
                row["id"]: (self._nodes[row["s"]], self._nodes[row["t"]], row["kind"])
                for row in self._connection.execute(
                    "MATCH (a)-[r]->(b) RETURN elementId(r) AS id, type(r) AS kind, "
                    "elementId(a) AS s, elementId(b) AS t"
                )
            }
            self._resources = resources.pop_all()

    @classmethod
    def from_connection(
        cls, connection: relate.Connection, node_keys: Mapping[str, NodeKey],
        edge_rows: Iterable[Mapping[str, str]],
    ) -> "SnapshotCypher":
        backend = cls.__new__(cls)
        backend._connection = connection
        backend._nodes = {element_id: encode_node_key(key) for element_id, key in node_keys.items()}
        backend._edges = {
            row["id"]: (backend._nodes[row["s"]], backend._nodes[row["t"]], row["kind"])
            for row in edge_rows
        }
        backend._resources = ExitStack()
        return backend

    def close(self) -> None:
        self._resources.close()

    def execute(self, query: str, params: dict[str, object], limit: int) -> dict[str, object]:
        started = perf_counter()
        try:
            if self._connection.classify(query, params).query_type != "r":
                raise CypherQueryError("readonly", "only read queries are allowed")
            cursor = self._connection.execute(query, params, read_only=True)
            try:
                columns = cursor.keys()
                records = cursor.fetchmany(limit + 1)
            finally:
                cursor.close()
        except relate.Error as error:
            kind = getattr(error, "kind", None)
            stage = getattr(error, "stage", None)
            if kind == "StatementTimeout":
                raise CypherQueryError("timeout", "query timed out") from error
            if kind == "AccessMode":
                raise CypherQueryError("readonly", "only read queries are allowed") from error
            if stage == "compile" or isinstance(error, relate.DataError):
                raise CypherQueryError("syntax", str(error)) from error
            raise
        return self._project(columns, records[:limit], len(records) > limit, (perf_counter() - started) * 1000)

    def _project(
        self, columns: list[str], records: list[relate.Record], row_cap: bool, elapsed_ms: float,
    ) -> dict[str, object]:
        rows: list[list[object]] = []
        nodes: set[str] = set()
        edges: set[EdgeTriple] = set()
        node_keys: list[str] = []
        edge_keys: list[dict[str, str]] = []
        response: dict[str, object] = {
            "columns": columns, "rows": rows, "nodeKeys": node_keys, "edgeKeys": edge_keys,
            "elapsedMs": elapsed_ms, "truncated": True, "truncatedBy": "bytes",
        }
        # Reserve the longest truncation flags, then account for each added JSON list item.
        size = len(encode_response(response)) + 1
        if size > _RESPONSE_BYTES:
            raise CypherQueryError("syntax", "result columns exceed the response budget")
        byte_cap = False
        for record in records:
            row: list[object] = []
            row_nodes: set[str] = set()
            row_edges: set[EdgeTriple] = set()
            for column in columns:
                cell_nodes: set[str] = set()
                cell_edges: set[EdgeTriple] = set()
                cell = self._cell(record[column], cell_nodes, cell_edges)
                if len(encode_response(cell)) > min(_CELL_BYTES, _RESPONSE_BYTES // 4):
                    row.append({"truncated": True})
                    byte_cap = True
                else:
                    row.append(cell)
                    row_nodes.update(cell_nodes)
                    row_edges.update(cell_edges)
            row_nodes.difference_update(nodes)
            row_edges.difference_update(edges)
            added = len(encode_response(row)) + bool(rows)
            added += sum(len(encode_response(key)) + 1 for key in row_nodes)
            added += sum(len(encode_response(_edge(*triple))) + 1 for triple in row_edges)
            if size + added > _RESPONSE_BYTES:
                byte_cap = True
                break
            size += added
            rows.append(row)
            nodes.update(row_nodes)
            edges.update(row_edges)
        return {
            **response, "nodeKeys": sorted(nodes), "edgeKeys": [_edge(*triple) for triple in sorted(edges)],
            "truncated": row_cap or byte_cap,
            "truncatedBy": "both" if row_cap and byte_cap else "rows" if row_cap else "bytes" if byte_cap else None,
        }

    def _cell(self, value: object, nodes: set[str], edges: set[EdgeTriple]) -> object:
        if isinstance(value, relate.Node):
            key = self._nodes.get(value.element_id)
            if key is None:
                return None
            nodes.add(key)
            props = value.properties
            label = props.get("name") or props.get("qualified_name") or props.get("path") or key
            return {"node": key, "label": str(label), "labels": sorted(value.labels)}
        if isinstance(value, relate.Relationship):
            triple = self._edges.get(value.element_id)
            if triple is None:
                return None
            edges.add(triple)
            s, t, kind = triple
            nodes.update((s, t))
            return {"edge": kind, "s": s, "t": t}
        if isinstance(value, relate.Path):
            return {"path": {
                "nodes": [self._cell(node, nodes, edges) for node in value.nodes],
                "relationships": [self._cell(rel, nodes, edges) for rel in value.relationships],
            }}
        if isinstance(value, Mapping):
            return {key: self._cell(cell, nodes, edges) for key, cell in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._cell(cell, nodes, edges) for cell in value]
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        return str(value)
