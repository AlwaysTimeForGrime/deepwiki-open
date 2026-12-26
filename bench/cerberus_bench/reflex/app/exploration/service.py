"""Bounded queries against one immutable, layout-valid published graph."""

from collections import deque
from collections.abc import Mapping
import re
from typing import TypedDict

from ...model.graph.identity import decode_node_key, encode_node_key
from ...model.graph.layout import stored_layout
from ...model.graph.records import Edge, NodeKey
from ...model.graph.traversal import index_edges
from ...ports.graph.reader import GraphReader

_ROUTES = {"/node", "/search", "/neighbors", "/path"}
_EDGE_LIMIT = 2000
_ARTIFACT = re.compile(r"[0-9a-f]{64}")
_REL_TYPE = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


class NodeBrief(TypedDict):
    nodeKey: str
    labels: list[str]
    group: str
    label: str
    path: str
    viz_x: float
    viz_y: float


def _bounded_int(params: Mapping[str, str], field: str, default: int, maximum: int) -> int:
    raw = params.get(field, str(default))
    if not raw.isascii() or not raw.isdecimal() or len(raw) > len(str(maximum)):
        raise ValueError(f"{field} must be an integer from 1 to {maximum}")
    value = int(raw)
    if not 1 <= value <= maximum:
        raise ValueError(f"{field} must be an integer from 1 to {maximum}")
    return value


def _relationship_types(params: Mapping[str, str]) -> frozenset[str] | None:
    if "types" not in params:
        return None
    if not params["types"]:
        return frozenset()
    types = frozenset(part.strip() for part in params["types"].split(","))
    if any(_REL_TYPE.fullmatch(kind) is None for kind in types):
        raise ValueError("types must be a comma-separated list of relationship names")
    return types


class QueryService:
    def __init__(self, graph: GraphReader, artifact_id: str) -> None:
        if graph.base_revision() is None:
            raise ValueError("query service requires a stamped snapshot")
        self._coordinates = stored_layout(graph)
        self._nodes = graph.nodes()
        self._artifact_id = artifact_id
        self._keys = {key: encode_node_key(key) for key in self._nodes}
        self._ordered = sorted(self._nodes, key=self._keys.__getitem__)
        self._edge_count = len(graph.edges())
        incident = index_edges(graph.edges(), direction="both")
        self._adjacency = {
            key: sorted(
                ((edge.end if edge.start == key else edge.start, edge) for _, edge in edges),
                key=lambda pair: (self._keys[pair[0]], pair[1].type),
            )
            for key, edges in incident.items()
        }

    def handle(
        self, path: str, query: Mapping[str, list[str]],
    ) -> tuple[int, dict[str, object]]:
        if path == "/health":
            return 200, {
                "ok": True, "artifactId": self._artifact_id,
                "nodes": len(self._nodes), "edges": self._edge_count,
            }
        if path not in _ROUTES:
            return 404, {"error": "unknown endpoint"}
        if any(len(values) != 1 for values in query.values()):
            return 400, {"error": "each parameter must appear once"}
        params = {name: values[0] for name, values in query.items()}
        expected = params.get("artifact", "")
        if _ARTIFACT.fullmatch(expected) is None:
            return 400, {"error": "artifact must be a full snapshot artifact ID"}
        if expected != self._artifact_id:
            return 409, {"error": "snapshot artifact mismatch", "artifactId": self._artifact_id}
        try:
            if path == "/search":
                return 200, self._search(params)
            if path == "/path":
                result = self._path(params)
                if result is None:
                    return 404, {"error": "no path within maxDepth", "path": None}
                return 200, result
            key = self._existing_key(params, "nodeKey")
            if path == "/neighbors":
                return 200, self._neighbors(key, params)
            return 200, {**self._brief(key), "props": dict(self._nodes[key].props)}
        except ValueError as error:
            return 400, {"error": str(error)}
        except KeyError:
            return 404, {"error": "unknown nodeKey"}

    def _existing_key(self, params: Mapping[str, str], field: str) -> NodeKey:
        key = decode_node_key(params.get(field, ""))
        if key not in self._nodes:
            raise KeyError(key)
        return key

    def _brief(self, key: NodeKey) -> NodeBrief:
        node = self._nodes[key]
        x, y = self._coordinates[key]
        props = node.props
        return {
            "nodeKey": self._keys[key],
            "labels": sorted(node.labels),
            "group": str(key[0]),
            "label": str(props.get("name") or props.get("qualified_name") or props.get("path") or key),
            "path": str(props.get("path") or ""),
            "viz_x": x,
            "viz_y": y,
        }

    def _search(self, params: Mapping[str, str]) -> dict[str, object]:
        limit = _bounded_int(params, "limit", 50, 200)
        text = params.get("q", "").strip().casefold()
        label = params.get("label", "").strip()
        if not text and not label:
            raise ValueError("q or label is required")
        hits = []
        for key in self._ordered:
            node = self._nodes[key]
            if label and label not in node.labels:
                continue
            if text and not any(
                isinstance(value, str) and text in value.casefold()
                for field in ("name", "qualified_name", "path", "signature")
                if (value := node.props.get(field)) is not None
            ):
                continue
            hits.append(self._brief(key))
            if len(hits) == limit:
                break
        return {"results": hits}

    def _walk(
        self, start: NodeKey, depth: int, types: frozenset[str] | None,
        *, stop: NodeKey | None = None, limit: int | None = None,
    ) -> dict[NodeKey, NodeKey | None]:
        previous: dict[NodeKey, NodeKey | None] = {start: None}
        queue = deque([(start, 0)])
        while queue:
            node, distance = queue.popleft()
            if node == stop:
                break
            if distance >= depth:
                continue
            for neighbor, edge in self._adjacency.get(node, ()):
                if neighbor in previous or (types is not None and edge.type not in types):
                    continue
                previous[neighbor] = node
                if limit is not None and len(previous) == limit:
                    return previous
                queue.append((neighbor, distance + 1))
        return previous

    def _neighbors(self, start: NodeKey, params: Mapping[str, str]) -> dict[str, object]:
        depth = _bounded_int(params, "depth", 1, 3)
        limit = _bounded_int(params, "limit", 200, 2000)
        kinds = _relationship_types(params)
        reached = self._walk(start, depth, kinds, limit=limit + 1)
        edges = [
            (self._keys[edge.start], self._keys[edge.end], edge.type)
            for key in reached
            for _, edge in self._adjacency.get(key, ())
            if edge.start == key and edge.end in reached
            and (kinds is None or edge.type in kinds)
        ]
        return {
            "center": self._keys[start],
            "nodes": [self._brief(key) for key in reached],
            "edges": [
                {"s": source, "t": target, "type": kind}
                for source, target, kind in sorted(edges)[:_EDGE_LIMIT]
            ],
        }

    def _path(self, params: Mapping[str, str]) -> dict[str, object] | None:
        depth = _bounded_int(params, "maxDepth", 12, 20)
        kinds = _relationship_types(params)
        start, end = (self._existing_key(params, field) for field in ("a", "b"))
        previous = self._walk(start, depth, kinds, stop=end)
        if end not in previous:
            return None
        reverse_path: list[str] = []
        current: NodeKey | None = end
        while current is not None:
            reverse_path.append(self._keys[current])
            current = previous[current]
        return {"path": reverse_path[::-1], "length": len(reverse_path) - 1}


__all__ = ["QueryService"]
