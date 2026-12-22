"""In-process graph view for the reflex pipeline pilot.

A ``GraphView`` is the pipeline's working medium: an immutable base store plus
a log of typed operations applied on top of it. Stages are functions
``stage(view, ctx) -> GraphView`` that read through the op log and return a
new view carrying their own ops — the input view is never mutated, and the
runner can inspect exactly which writes a stage made without diffing.

Ops mirror the writers' existing identity conventions: symbol nodes key on
``(label, name, path, line_number, occurrence_index)``, File on ``path``,
Repository on ``path``, ExternalFunction on ``qualified_name``. Edge keys add
the type's merge identity — for ``CALLS_EXTERNAL`` that is
``(line_number, call_col, source)`` so parallel provenance edges coexist.

The base store is seeded once from a validated SCIP index; everything after
that is ops. ``materialize()`` folds the log into concrete dicts for
verification, normalization, and publication.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from . import nodes as nodes_mod

# Node key conventions. Symbol nodes carry their full MERGE identity; File and
# Repository key on path; ExternalFunction on its qualified name.
NodeKey = tuple[Any, ...]
EdgeKey = tuple[Any, ...]


def symbol_key(label: str, name: str, path: str, line: int, occ: int) -> NodeKey:
    return (label, name, path, line, occ)


def file_key(path: str) -> NodeKey:
    return ("File", path)


def repo_key(path: str) -> NodeKey:
    return ("Repository", path)


def external_key(qualified_name: str) -> NodeKey:
    return ("ExternalFunction", qualified_name)


@dataclass(frozen=True)
class Node:
    labels: frozenset[str]
    props: Mapping[str, Any]


@dataclass(frozen=True)
class Edge:
    type: str
    start: NodeKey
    end: NodeKey
    props: Mapping[str, Any]


# --- ops -----------------------------------------------------------------


@dataclass(frozen=True)
class SetProp:
    """Set one property on an existing node (the spans stage's write)."""

    node: NodeKey
    prop: str
    value: Any


@dataclass(frozen=True)
class UpsertNode:
    """MERGE a node by key and SET the given properties."""

    key: NodeKey
    labels: frozenset[str]
    props: Mapping[str, Any]


@dataclass(frozen=True)
class UpsertEdge:
    """MERGE an edge by key and SET the given properties."""

    key: EdgeKey
    type: str
    start: NodeKey
    end: NodeKey
    props: Mapping[str, Any]


@dataclass(frozen=True)
class DeleteEdges:
    """Delete edges matching a selector.

    ``edge_type`` restricts the type; ``props`` are equality conditions on
    edge properties (e.g. ``{"source": "pyrefly-lsp-call-hierarchy"}``);
    ``start_in`` optionally restricts to edges whose start node is one of the
    given node keys — the LSP writer's per-caller authoritative refresh.
    """

    edge_type: str
    props: Mapping[str, Any] = field(default_factory=dict)
    start_in: frozenset[NodeKey] = field(default_factory=frozenset)


Op = SetProp | UpsertNode | UpsertEdge | DeleteEdges


# --- store ----------------------------------------------------------------


@dataclass
class _Store:
    nodes: dict[NodeKey, Node] = field(default_factory=dict)
    edges: dict[EdgeKey, Edge] = field(default_factory=dict)


class GraphView:
    """Base store plus an ordered op log.

    Reads resolve ops newest-first over the base store; ``materialize`` folds
    everything into plain dicts. ``apply`` returns a new view — cheap, since
    the base store is shared and only the op tuple grows.
    """

    __slots__ = ("_base", "_ops", "_mat", "meta")

    def __init__(
        self,
        base: _Store | None = None,
        ops: tuple[Op, ...] = (),
        meta: Mapping[str, Any] | None = None,
    ) -> None:
        self._base: _Store = base if base is not None else _Store()
        self._ops: tuple[Op, ...] = ops
        self._mat: tuple[dict[NodeKey, Node], dict[EdgeKey, Edge]] | None = None
        self.meta: dict[str, object] = dict(meta or {})

    # -- construction ------------------------------------------------------

    @classmethod
    def empty(cls) -> GraphView:
        return cls()

    @classmethod
    def from_records(
        cls, nodes: Mapping[NodeKey, Node], edges: Mapping[EdgeKey, Edge]
    ) -> GraphView:
        """Take a snapshot of an invocation-local Cypher workspace."""
        return cls(_Store(dict(nodes), dict(edges)))

    @classmethod
    def seed_scip(cls, index: Any, root: Path) -> GraphView:
        """Seed Repository/File/symbol nodes and CONTAINS edges from SCIP.

        Mirrors what the ``nodes`` stage writes: one Repository per project
        root, one File per indexed document, symbol nodes keyed by their
        SCIP-derived identity, and ``CONTAINS`` edges Repository->File and
        File->symbol.
        """
        rows, file_map = nodes_mod.extract_nodes(index, root)
        base = _Store()
        root_posix = root.as_posix()

        repo = repo_key(root_posix)
        base.nodes[repo] = Node(
            frozenset({"Repository"}),
            MappingProxyType(
                {"path": root_posix, "name": root.name, "is_dependency": False}
            ),
        )
        for abspath, rel in file_map.items():
            fk = file_key(abspath)
            base.nodes[fk] = Node(
                frozenset({"File"}),
                MappingProxyType(
                    {
                        "path": abspath,
                        "name": Path(abspath).name,
                        "relative_path": rel,
                        "language": "python",
                        "is_dependency": False,
                    }
                ),
            )
            base.edges[("CONTAINS", repo, fk)] = Edge(
                "CONTAINS", repo, fk, MappingProxyType({})
            )

        for row in rows:
            rel = row["path"].removeprefix(root_posix + "/")
            key = symbol_key(
                row["label"], row["name"], row["path"], row["line"], row["occ"]
            )
            base.nodes[key] = Node(
                frozenset({row["label"]}),
                MappingProxyType(
                    {
                        "name": row["name"],
                        "path": row["path"],
                        "line_number": row["line"],
                        "end_line": row["end_line"],
                        "occurrence_index": row["occ"],
                        "lang": "python",
                        "is_dependency": False,
                        "relative_path": rel,
                    }
                ),
            )
            fk = file_key(row["path"])
            base.edges[("CONTAINS", fk, key)] = Edge(
                "CONTAINS", fk, key, MappingProxyType({})
            )
        return cls(base)

    # -- mutation ----------------------------------------------------------

    def apply(self, *ops: Op) -> GraphView:
        """Return a new view with ``ops`` appended to the log."""
        return GraphView(self._base, self._ops + tuple(ops), self.meta)

    # -- reads ---------------------------------------------------------------

    def materialize(self) -> tuple[dict[NodeKey, Node], dict[EdgeKey, Edge]]:
        """Fold the op log into concrete node/edge dicts."""
        if self._mat is not None:
            return self._mat
        nodes: dict[NodeKey, Node] = dict(self._base.nodes)
        edges: dict[EdgeKey, Edge] = dict(self._base.edges)
        for op in self._ops:
            if isinstance(op, SetProp):
                node = nodes.get(op.node)
                if node is not None:
                    nodes[op.node] = Node(
                        node.labels,
                        MappingProxyType({**node.props, op.prop: op.value}),
                    )
            elif isinstance(op, UpsertNode):
                existing = nodes.get(op.key)
                labels = op.labels | (existing.labels if existing else frozenset())
                props: dict[str, Any] = dict(existing.props) if existing else {}
                props.update(op.props)
                nodes[op.key] = Node(labels, MappingProxyType(props))
            elif isinstance(op, UpsertEdge):
                existing = edges.get(op.key)
                props = dict(existing.props) if existing else {}
                props.update(op.props)
                edges[op.key] = Edge(
                    op.type, op.start, op.end, MappingProxyType(props)
                )
            elif isinstance(op, DeleteEdges):
                for key in [
                    k
                    for k, e in edges.items()
                    if e.type == op.edge_type
                    and all(e.props.get(p) == v for p, v in op.props.items())
                    and (not op.start_in or e.start in op.start_in)
                ]:
                    del edges[key]
        self._mat = (nodes, edges)
        return self._mat

    def nodes(self) -> dict[NodeKey, Node]:
        return self.materialize()[0]

    def edges(self) -> dict[EdgeKey, Edge]:
        return self.materialize()[1]

    def node(self, key: NodeKey) -> Node | None:
        return self.nodes().get(key)

    def ops_since(self, other: GraphView) -> tuple[Op, ...]:
        """Ops this view added on top of ``other``'s log.

        Only meaningful when ``other`` is a prefix of this view's history —
        i.e. the stage received ``other`` and returned this.
        """
        if self._base is not other._base or self._ops[: len(other._ops)] != other._ops:
            raise ValueError("views do not share a common base/history")
        return self._ops[len(other._ops) :]

    def fork(self) -> GraphView:
        """An independent view sharing this view's base and op history.

        Reads see everything this view sees; ``apply`` on the fork appends
        to the fork's own log, leaving this view untouched. This is what a
        parallel-batch member runs against — its result's
        ``ops_since(input)`` isolates its writes for the runner to validate
        and compose.
        """
        return GraphView(self._base, self._ops, self.meta)


def node_labels(node: Node) -> set[str]:
    return set(node.labels)


def prop(node: Node, name: str, default: Any = None) -> Any:
    return node.props.get(name, default)


def node_key_of(labels: Iterable[str], props: Mapping[str, Any]) -> NodeKey:
    """Derive a node's identity key from its labels and properties.

    Inverse of the key conventions used at construction — lets a reader
    (publisher, normalizer) recover keys for nodes materialized from any
    backing store.
    """
    label_set = set(labels)
    for label in ("ExternalFunction", "ExternalClass", "Module"):
        if label in label_set:
            name = props.get("name")
            if label == "ExternalFunction":
                qn = props.get("qualified_name")
                return external_key(str(qn)) if qn else (label, "name", name)
            return (label, name)
    if "Chunk" in label_set:
        return ("Chunk", props["path"], props["chunk_index"])
    if "ReflexRevision" in label_set:
        return ("ReflexRevision", props["revision"])
    if "ReflexEvidence" in label_set:
        return ("ReflexEvidence", props["id"])
    if "File" in label_set:
        return file_key(str(props.get("path")))
    if "Repository" in label_set:
        return repo_key(str(props.get("path")))
    for label in ("Function", "Class", "Variable"):
        if label in label_set:
            return symbol_key(
                label,
                str(props.get("name")),
                str(props.get("path")),
                int(props.get("line_number") or 0),
                int(props.get("occurrence_index") or 0),
            )
    raise ValueError(f"no graph identity for labels {sorted(label_set)}")
