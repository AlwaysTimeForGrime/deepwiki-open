"""Canonical graph and query-row forms shared by publication and comparison."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from operator import itemgetter
from pathlib import Path
from typing import Protocol, TypeGuard, runtime_checkable

from .records import Edge, EdgeKey, Node, NodeKey, node_key_of

type _TaggedProps = tuple[tuple[str, tuple[object, ...]], ...]
type _NormalizedNode = tuple[tuple[str, ...], _TaggedProps]
type _NormalizedEdge = tuple[
    str, tuple[object, ...], tuple[object, ...], _TaggedProps
]
Normalized = tuple[tuple[_NormalizedNode, ...], tuple[_NormalizedEdge, ...]]

_ENGINE_ID_KEYS = {"engine_id", "element_id", "elementid"}


@runtime_checkable
class _MaterializableGraph(Protocol):
    def materialize(self) -> tuple[Mapping[NodeKey, Node], Mapping[EdgeKey, Edge]]: ...


@runtime_checkable
class _CallableRecords(Protocol):
    def nodes(self) -> Mapping[NodeKey, Node]: ...

    def edges(self) -> Mapping[EdgeKey, Edge]: ...


@runtime_checkable
class _AttributeRecords(Protocol):
    @property
    def nodes(self) -> Mapping[NodeKey, Node]: ...

    @property
    def edges(self) -> Mapping[EdgeKey, Edge]: ...


type _GraphRecordsSource = (
    _MaterializableGraph | _CallableRecords | _AttributeRecords
)


def _graph_records(
    graph: _GraphRecordsSource,
) -> tuple[Mapping[NodeKey, Node], Mapping[EdgeKey, Edge]]:
    if isinstance(graph, _MaterializableGraph):
        return graph.materialize()
    # ``nodes``/``edges`` arrive either as bound methods (graph readers) or
    # as plain mappings (GraphSlice/GraphSnapshot records); the union cannot
    # express callable-vs-value, so this stays a deliberately small shim.
    nodes_attr = getattr(graph, "nodes")
    edges_attr = getattr(graph, "edges")
    nodes = nodes_attr() if callable(nodes_attr) else nodes_attr
    edges = edges_attr() if callable(edges_attr) else edges_attr
    return nodes, edges


def _canonical_prop_value(value: object) -> tuple[object, ...]:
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
            tuple(
                sorted(
                    (str(key), _canonical_prop_value(item))
                    for key, item in value.items()
                )
            ),
        )
    if isinstance(value, (list, tuple)):
        return ("sequence", tuple(_canonical_prop_value(item) for item in value))
    return (type(value).__name__, repr(value))


def _canonical_props(props: Mapping[str, object]) -> _TaggedProps:
    return tuple(
        sorted(
            (k, _canonical_prop_value(v)) for k, v in props.items() if v is not None
        )
    )


def normalize_view(view: _GraphRecordsSource) -> Normalized:
    """Canonical (nodes, edges) tuples from a graph value or reader."""
    nodes, edges = _graph_records(view)
    n_out = tuple(
        sorted(
            (tuple(sorted(n.labels)), _canonical_props(n.props))
            for n in nodes.values()
        )
    )
    e_out = tuple(
        sorted(
            (
                e.type,
                node_key_of(nodes[e.start].labels, nodes[e.start].props),
                node_key_of(nodes[e.end].labels, nodes[e.end].props),
                _canonical_props(e.props),
            )
            for e in edges.values()
        )
    )
    return n_out, e_out


_STUB_ROOT_MARKERS = (
    ("/typeshed/", "<typeshed>/"),
    ("/typings/", "<typings>/"),
    ("/site-packages/", "<site-packages>/"),
)


def portable_normalized_view(view: _GraphRecordsSource, root: str | Path) -> object:
    """JSON-compatible normalized graph with checkout-root placeholders.

    ``stub_path`` properties additionally collapse stub-root prefixes
    (typeshed, repository typings, site-packages) so relocated builds hash
    identically. The stub rules apply only inside ``stub_path`` — ordinary
    source paths that happen to contain those segments (for example
    ``first/typings/x.py`` vs ``second/typings/x.py``) must stay distinct.
    """
    root_text = Path(root).resolve().as_posix()

    def scrub_str(value: str, *, stub_path: bool) -> str:
        if stub_path:
            # ``/typeshed/`` first because typeshed lives under ``typings/``.
            for marker, placeholder in _STUB_ROOT_MARKERS:
                if marker in value:
                    return placeholder + value.rsplit(marker, 1)[1]
        if value == root_text:
            return "<root>"
        if value.startswith(root_text + "/"):
            return "<root>/" + value[len(root_text) + 1 :]
        return value

    def scrub_tagged(tagged: tuple[object, ...], *, stub_path: bool) -> tuple[object, ...]:
        tag = tagged[0]
        if tag == "str":
            text = tagged[1]
            if isinstance(text, str):
                return ("str", scrub_str(text, stub_path=stub_path))
            return tagged
        if tag == "map":
            entries = tagged[1]
            if not isinstance(entries, tuple):
                return tagged
            return (
                "map",
                tuple(
                    (
                        scrub_str(key, stub_path=False)
                        if isinstance(key, str)
                        else key,
                        scrub_tagged(item, stub_path=stub_path),
                    )
                    for key, item in entries
                ),
            )
        if tag == "sequence":
            items = tagged[1]
            if not isinstance(items, tuple):
                return tagged
            return (
                "sequence",
                tuple(scrub_tagged(item, stub_path=stub_path) for item in items),
            )
        return tagged

    def scrub_key(key: tuple[object, ...]) -> tuple[object, ...]:
        return tuple(
            scrub_str(item, stub_path=False) if isinstance(item, str) else item
            for item in key
        )

    def scrub_props(props: _TaggedProps) -> _TaggedProps:
        return tuple(
            (name, scrub_tagged(tagged, stub_path=(name == "stub_path")))
            for name, tagged in props
        )

    nodes, edges = normalize_view(view)
    n_out = tuple((labels, scrub_props(props)) for labels, props in nodes)
    e_out = tuple(
        (kind, scrub_key(start), scrub_key(end), scrub_props(props))
        for kind, start, end, props in edges
    )
    portable = (n_out, e_out)
    return json.loads(json.dumps(portable, ensure_ascii=False, sort_keys=True))


# --- canonical query row comparison ---------------------------------------


def _canonical_scalar(value: object) -> tuple[object, ...]:
    """Type-tagged scalar with a deterministic total ordering."""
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
    return (type(value).__name__, repr(value))


class _NodeObject(Protocol):
    labels: Iterable[object]
    properties: Mapping[str, object]


class _RelationshipObject(Protocol):
    type: object
    properties: Mapping[str, object]


type _NodeLike = Mapping[str, object] | _NodeObject
type _RelationshipLike = Mapping[str, object] | _RelationshipObject


def _is_node_value(value: object) -> TypeGuard[_NodeLike]:
    if isinstance(value, Mapping):
        return {"labels", "properties"} <= value.keys() and (
            "id" in value or "element_id" in value
        )
    return hasattr(value, "labels") and hasattr(value, "properties")


def _is_relationship_value(value: object) -> TypeGuard[_RelationshipLike]:
    if isinstance(value, Mapping):
        return "type" in value and "properties" in value and any(
            key in value
            for key in ("start_node", "end_node", "start_node_id", "end_node_id")
        )
    return (
        hasattr(value, "type")
        and hasattr(value, "properties")
        and (hasattr(value, "start_node") or hasattr(value, "start_node_id"))
    )


def _node_parts(value: _NodeLike) -> tuple[Iterable[object], Mapping[str, object]]:
    if isinstance(value, Mapping):
        labels = value.get("labels")
        props = value.get("properties")
        return (
            labels if isinstance(labels, Iterable) else (),
            props if isinstance(props, Mapping) else {},
        )
    return value.labels, value.properties


def _canonical_node(value: _NodeLike) -> tuple[object, ...]:
    labels, props = _node_parts(value)
    return (
        "node",
        tuple(sorted(str(label) for label in labels)),
        _canon_props(props),
    )


def _node_tokens(value: _NodeLike) -> tuple[object, ...]:
    tokens: list[object] = []
    if isinstance(value, Mapping):
        candidates = (value.get("element_id"), value.get("id"))
    else:
        candidates = (
            getattr(value, "element_id", None),
            getattr(value, "id", None),
        )
    for token in candidates:
        if token is not None and token not in tokens:
            tokens.append(token)
    return tuple(tokens)


def _node_index(rows: list[dict[str, object]]) -> dict[object, object]:
    """Map workspace-local node tokens to semantic nodes within one result."""
    ambiguous = object()
    index: dict[object, object] = {}

    def visit(value: object) -> None:
        if _is_node_value(value):
            semantic = _canonical_node(value)
            for token in _node_tokens(value):
                if token not in index:
                    index[token] = semantic
                elif index[token] != semantic:
                    index[token] = ambiguous
        elif isinstance(value, Mapping):
            for item in value.values():
                visit(item)
        elif isinstance(value, (list, tuple, set, frozenset)):
            for item in value:
                visit(item)

    for row in rows:
        for value in row.values():
            visit(value)
    return {token: value for token, value in index.items() if value is not ambiguous}


def _endpoint_semantic(
    raw: object, nodes: Mapping[object, object]
) -> tuple[object, ...]:
    if _is_node_value(raw):
        return ("endpoint", _canonical_node(raw))
    if isinstance(raw, Mapping):
        tokens = (raw.get("element_id"), raw.get("id"))
    elif isinstance(raw, (str, int)):
        tokens = (raw,)
    else:
        tokens = (
            getattr(raw, "element_id", None),
            getattr(raw, "id", None),
        )
    for token in tokens:
        if token is not None and token in nodes:
            return ("endpoint", nodes[token])
    return ("endpoint-unresolved",)


def _relationship_endpoint(
    value: object, side: str, nodes: Mapping[object, object]
) -> tuple[object, ...]:
    if isinstance(value, Mapping):
        raw = value.get(f"{side}_node", value.get(f"{side}_node_id"))
    else:
        raw = getattr(
            value, f"{side}_node", getattr(value, f"{side}_node_id", None)
        )
    return _endpoint_semantic(raw, nodes)


def _canonical_relationship(
    value: _RelationshipLike, nodes: Mapping[object, object]
) -> tuple[object, ...]:
    if isinstance(value, Mapping):
        kind = value.get("type")
        raw_props = value.get("properties")
        props = raw_props if isinstance(raw_props, Mapping) else {}
    else:
        kind = value.type
        props = value.properties
    return (
        "relationship",
        str(kind),
        _relationship_endpoint(value, "start", nodes),
        _relationship_endpoint(value, "end", nodes),
        _canon_props(props),
    )


def _canon_props(props: Mapping[str, object]) -> tuple[tuple[str, object], ...]:
    return tuple(
        sorted(
            (key, _canonical_value(value))
            for key, value in props.items()
        )
    )


def _canonical_value(
    value: object,
    *,
    unordered: bool = False,
    nodes: Mapping[object, object] | None = None,
) -> tuple[object, ...]:
    """Convert engine values to immutable, type-distinct semantic values."""
    if _is_node_value(value):
        return _canonical_node(value)
    if _is_relationship_value(value):
        return _canonical_relationship(value, nodes or {})
    if isinstance(value, Mapping):
        items = (
            (_canonical_scalar(key), _canonical_value(item, nodes=nodes))
            for key, item in value.items()
        )
        return ("map", tuple(sorted(items)))
    if isinstance(value, (list, tuple)):
        items = tuple(_canonical_value(item, nodes=nodes) for item in value)
        return ("unordered", tuple(sorted(items))) if unordered else ("sequence", items)
    if isinstance(value, (set, frozenset)):
        return (
            "set",
            tuple(sorted(_canonical_value(item, nodes=nodes) for item in value)),
        )
    return _canonical_scalar(value)


def canonical_rows(
    rows: Iterable[Mapping[str, object]],
    *,
    unordered_columns: frozenset[str] = frozenset(),
) -> tuple[tuple[tuple[str, object], ...], ...]:
    """Compare typed row multisets, reordering only explicitly declared columns."""
    materialized = [dict(row) for row in rows]
    nodes = _node_index(materialized)
    canonical = []
    for row in materialized:
        items = []
        for key, value in row.items():
            if key.lower() in _ENGINE_ID_KEYS:
                continue
            items.append(
                (key, _canonical_value(value, unordered=key in unordered_columns, nodes=nodes))
            )
        canonical.append(tuple(sorted(items, key=itemgetter(0))))
    return tuple(sorted(canonical))
