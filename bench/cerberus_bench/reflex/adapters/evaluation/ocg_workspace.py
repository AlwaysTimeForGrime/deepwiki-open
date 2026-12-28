"""OCG-backed invocation-local workspace adapter (lazy provider import)."""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Protocol, cast

from ...model.graph.records import (
    Edge,
    EdgeKey,
    Node,
    NodeKey,
    PropertyValue,
    is_property_value,
    node_key_of,
)
from ...model.graph.revision import GraphRecordsSource, _graph_records, revision_from_nodes
from ...model.graph.snapshot import GraphSnapshot
from ...ports.evaluation.workspace import (
    QueryOutcome,
    UnsupportedEngineError,
    WorkspaceDiagnostic,
    WorkspaceSeedError,
    validate_access,
)


class _OcgGraph(Protocol):
    def bulk_create_nodes(
        self, rows: list[tuple[list[str], dict[str, object]]]
    ) -> list[object]: ...

    def bulk_create_relationships(
        self, rows: list[tuple[object, object, str, dict[str, object]]]
    ) -> object: ...

    def execute(
        self, query: str, params: dict[str, object] | None = None
    ) -> Iterable[Mapping[str, object]]: ...


def _cypher_props(props: Mapping[str, object]) -> dict[str, object]:
    """Cypher property semantics: a null value means the key is absent."""
    return {key: value for key, value in props.items() if value is not None}


def _as_labels(value: object) -> frozenset[str]:
    if not isinstance(value, Iterable) or isinstance(value, (str, bytes)):
        raise ValueError(f"expected label collection, got {type(value).__name__}")
    return frozenset(str(item) for item in value)


def _as_props(value: object) -> dict[str, PropertyValue]:
    if not isinstance(value, Mapping):
        raise ValueError(f"expected property mapping, got {type(value).__name__}")
    out: dict[str, PropertyValue] = {}
    for key, item in value.items():
        if not is_property_value(item):
            raise ValueError(
                f"expected PropertyValue for {key!r}, got {type(item).__name__}"
            )
        out[str(key)] = item
    return out


def _as_mapping(value: object, *, role: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"expected mapping for {role}, got {type(value).__name__}")
    return value


class OcgWorkspace:
    """OCG workspace backed by the locked ``ocg`` Python package."""

    engine = "ocg"

    def __init__(self) -> None:
        try:
            import ocg
        except Exception as exc:  # pragma: no cover - dependency is locked
            raise UnsupportedEngineError(f"unsupported engine 'ocg': {exc}") from exc
        self._graph: _OcgGraph | None = cast(_OcgGraph, ocg.Graph())
        self._closed = False

    def _require_graph(self) -> _OcgGraph:
        graph = self._graph
        if graph is None or self._closed:
            raise RuntimeError("ocg workspace is closed")
        return graph

    def seed(self, graph: GraphRecordsSource) -> None:
        nodes, edges = _graph_records(graph)
        ocg_graph = self._require_graph()
        try:
            ordered_keys = sorted(nodes, key=repr)
            node_rows = [
                (sorted(nodes[key].labels), _cypher_props(nodes[key].props))
                for key in ordered_keys
            ]
            ids = ocg_graph.bulk_create_nodes(node_rows)
            element_ids = dict(zip(ordered_keys, ids, strict=True))
            edge_rows = []
            for key in sorted(edges, key=repr):
                edge = edges[key]
                try:
                    start = element_ids[edge.start]
                    end = element_ids[edge.end]
                except KeyError as exc:
                    raise ValueError(f"edge {edge.type} references a missing node") from exc
                edge_rows.append((start, end, edge.type, _cypher_props(edge.props)))
            ocg_graph.bulk_create_relationships(edge_rows)
        except Exception as exc:
            raise WorkspaceSeedError(f"ocg seed failed: {exc}") from exc

    def execute(
        self,
        query: str,
        params: Mapping[str, object] | None = None,
        *,
        access: str = "read",
    ) -> QueryOutcome:
        validate_access(access)
        ocg_graph = self._require_graph()
        started = time.perf_counter()
        try:
            raw_rows = ocg_graph.execute(query, dict(params or {}))
            rows = tuple(dict(row) for row in raw_rows)
        except Exception as exc:
            return QueryOutcome(
                diagnostic=WorkspaceDiagnostic(
                    self.engine,
                    "execute",
                    f"{type(exc).__name__}: {exc}",
                ),
                elapsed_seconds=time.perf_counter() - started,
            )
        return QueryOutcome(rows=rows, elapsed_seconds=time.perf_counter() - started)

    def snapshot(self) -> GraphSnapshot:
        ocg_graph = self._require_graph()
        nodes: dict[NodeKey, Node] = {}
        element_keys: dict[object, NodeKey] = {}
        node_rows = ocg_graph.execute("MATCH (n) RETURN n AS node")
        for row in node_rows:
            payload = _as_mapping(row["node"], role="node")
            labels = _as_labels(payload["labels"])
            props = _as_props(payload["properties"])
            key = node_key_of(labels, props)
            if key in nodes:
                raise ValueError(f"duplicate graph identity {key!r}")
            element_keys[payload["id"]] = key
            nodes[key] = Node(labels, props)

        edges: dict[EdgeKey, Edge] = {}
        counts: dict[tuple[str, NodeKey, NodeKey], int] = defaultdict(int)
        edge_rows = ocg_graph.execute("MATCH ()-[r]->() RETURN r AS rel")
        for row in edge_rows:
            payload = _as_mapping(row["rel"], role="rel")
            rel_type = str(payload["type"])
            start = element_keys[payload["start_node_id"]]
            end = element_keys[payload["end_node_id"]]
            group = (rel_type, start, end)
            number = counts[group]
            counts[group] += 1
            edges[(*group, number)] = Edge(
                rel_type, start, end, _as_props(payload["properties"])
            )
        return GraphSnapshot(
            nodes=nodes,
            edges=edges,
            base_revision=revision_from_nodes(nodes),
        )

    def close(self) -> None:
        self._graph = None
        self._closed = True


__all__ = ["OcgWorkspace"]
