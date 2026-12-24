"""Slice 17: hardened retrieval indexing/querying and symbol lookup."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, cast, override

import pytest

from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.app.exploration.symbols import (
    find_symbols,
    lookup_symbols,
)
from cerberus_bench.reflex.app.exploration.traversal import traverse
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.app.retrieval.retrieval import (
    attach_embeddings,
    index_metadata,
    search,
)
from cerberus_bench.reflex.cli import retrieve as retrieval_cli
from cerberus_bench.reflex.model.graph.records import (
    Edge,
    EdgeKey,
    Node,
    NodeKey,
    symbol_key,
)
from cerberus_bench.reflex.model.graph.revision import GraphRevision
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot, SnapshotTarget
from cerberus_bench.reflex.model.retrieval.retrieval import IndexMetadata
from cerberus_bench.reflex.ports.graph.store import UnstampedSnapshotError
from cerberus_bench.reflex.ports.retrieval.embedder import Embedder
from test_reflex_evidence_gate import REVISION, _snapshot_view

CHUNKS = [
    ("docs/a.py", 0, 1, 2, "alpha chunk", None),
    ("docs/b.py", 0, 1, 2, "beta chunk", None),
]


class _Embedder:
    provider = "fixture"
    model = "fixture-1"

    def __init__(self, query_vector: Sequence[float] | None = None) -> None:
        self.query_vector = list(query_vector) if query_vector is not None else [1.0, 0.0]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0, float(index)] for index, _ in enumerate(texts)]

    def embed_document_groups(
        self, groups: Sequence[Sequence[str]]
    ) -> list[list[float]]:
        return self.embed_documents([text for group in groups for text in group])

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [list(self.query_vector) for _ in texts]


class _Reranker:
    def __init__(self, order: Any) -> None:
        self.order = order
        self.calls: list[tuple[str, list[str], int]] = []

    def rank(
        self, query: str, candidates: Sequence[str], *, top_k: int
    ) -> list[int]:
        self.calls.append((query, list(candidates), top_k))
        return self.order


def _indexed(tmp_path: Path, embedder: Embedder | None = None) -> GraphView:
    view, _root = _snapshot_view(tmp_path, chunks=list(CHUNKS))
    return attach_embeddings(view, embedder or _Embedder())


def _with_revision_props(view: GraphView, **props: object) -> GraphView:
    nodes = dict(view.nodes())
    for key, node in nodes.items():
        if "ReflexRevision" in node.labels:
            merged = dict(node.props)
            merged.update(props)
            nodes[key] = Node(node.labels, merged)
    return GraphView.from_records(nodes, view.edges())


def _map_chunk(view: GraphView, index: int, fn: Callable[[Node], Node]) -> GraphView:
    nodes = dict(view.nodes())
    seen = 0
    for key, node in nodes.items():
        if "Chunk" not in node.labels:
            continue
        if seen == index:
            nodes[key] = fn(node)
        seen += 1
    return GraphView.from_records(nodes, view.edges())


def _drop_vector(node: Node) -> Node:
    return Node(
        node.labels,
        {k: v for k, v in node.props.items() if k != "semantic_vector"},
    )


# --- index metadata ----------------------------------------------------------


def test_index_metadata_absent_partial_and_malformed(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path, chunks=CHUNKS)
    assert index_metadata(view) is None

    malformed = [
        {"embedding_provider": "fixture"},
        {"embedding_model": "fixture-1"},
        {"embedding_dimensions": 2},
        {"embedding_provider": "fixture", "embedding_model": "fixture-1"},
        {
            "embedding_provider": "",
            "embedding_model": "m",
            "embedding_dimensions": 2,
        },
        {
            "embedding_provider": "p",
            "embedding_model": "",
            "embedding_dimensions": 2,
        },
        {
            "embedding_provider": "p",
            "embedding_model": "m",
            "embedding_dimensions": 0,
        },
        {
            "embedding_provider": "p",
            "embedding_model": "m",
            "embedding_dimensions": -3,
        },
        {
            "embedding_provider": "p",
            "embedding_model": "m",
            "embedding_dimensions": True,
        },
        {
            "embedding_provider": "p",
            "embedding_model": "m",
            "embedding_dimensions": 2.0,
        },
        {
            "embedding_provider": "p",
            "embedding_model": "m",
            "embedding_dimensions": "2",
        },
    ]
    for props in malformed:
        with pytest.raises(ValueError):
            index_metadata(_with_revision_props(view, **props))


def test_index_metadata_roundtrips_validated_fields(tmp_path: Path) -> None:
    indexed = _indexed(tmp_path)
    assert index_metadata(indexed) == IndexMetadata("fixture", "fixture-1", 2)


# --- indexing preconditions --------------------------------------------------


def test_attach_requires_stamped_graph(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path, chunks=CHUNKS)

    class Unstamped(GraphView):
        @override
        def base_revision(self) -> GraphRevision | None:
            return None

    unstamped = Unstamped.from_records(view.nodes(), view.edges())
    with pytest.raises(UnstampedSnapshotError):
        attach_embeddings(unstamped, _Embedder())


def test_attach_rejects_invalid_provider_identity(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path, chunks=CHUNKS)

    class NoProvider:
        provider = ""
        model = "fixture-1"

    class NoModel:
        provider = "fixture"
        model: str | None = None

    with pytest.raises(ValueError, match="provider identity"):
        attach_embeddings(view, cast(Embedder, NoProvider()))
    with pytest.raises(ValueError, match="model identity"):
        attach_embeddings(view, cast(Embedder, NoModel()))


# --- search validation --------------------------------------------------------


def test_search_requires_index_metadata(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path, chunks=CHUNKS)
    with pytest.raises(ValueError, match="no embedding metadata"):
        search(view, "q", _Embedder(), top_k=1)


def test_search_compares_query_width_to_recorded_dimensions(tmp_path: Path) -> None:
    indexed = _indexed(tmp_path)
    wide = _Embedder(query_vector=[1.0, 0.0, 0.0])
    with pytest.raises(ValueError, match="dimensions differ"):
        search(indexed, "q", wide, top_k=1)


def test_search_rejects_missing_and_malformed_stored_vectors(tmp_path: Path) -> None:
    indexed = _indexed(tmp_path)

    missing = _map_chunk(indexed, 0, _drop_vector)
    with pytest.raises(ValueError, match="incomplete"):
        search(missing, "q", _Embedder(), top_k=1)

    def _wrong_width_fn(node: Node) -> Node:
        return Node(node.labels, {**node.props, "semantic_vector": [1.0, 0.0, 0.0]})

    wrong_width = _map_chunk(indexed, 1, _wrong_width_fn)
    with pytest.raises(ValueError, match="dimensions differ"):
        search(wrong_width, "q", _Embedder(), top_k=1)

    for bad in ("not-a-vector", [1.0, "x"], [True, 0.0], [1.0, float("nan")], 3.5):
        def _bad_vec_fn(node: Node, value: object = bad) -> Node:
            return Node(node.labels, {**node.props, "semantic_vector": value})

        malformed = _map_chunk(indexed, 0, _bad_vec_fn)
        with pytest.raises(ValueError, match="malformed"):
            search(malformed, "q", _Embedder(), top_k=1)

    class _OtherEmbedder(_Embedder):
        provider = "other-provider"

    with pytest.raises(ValueError, match="must match the indexed snapshot"):
        search(indexed, "q", _OtherEmbedder(), top_k=1)


def test_search_reports_fully_missing_vector_index(tmp_path: Path) -> None:
    indexed = _indexed(tmp_path)
    stripped = _map_chunk(indexed, 0, _drop_vector)
    stripped = _map_chunk(stripped, 1, _drop_vector)
    with pytest.raises(ValueError, match="2 of 2 chunks"):
        search(stripped, "q", _Embedder(), top_k=1)


def test_search_with_metadata_but_no_chunk_nodes(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path)
    stamped = _with_revision_props(
        view,
        embedding_provider="fixture",
        embedding_model="fixture-1",
        embedding_dimensions=2,
    )
    with pytest.raises(ValueError, match="no chunk vectors"):
        search(stamped, "q", _Embedder(), top_k=1)


def test_search_keeps_cosine_order_and_deterministic_ties(tmp_path: Path) -> None:
    indexed = _indexed(tmp_path)
    first = search(indexed, "q", _Embedder(), top_k=2)
    second = search(indexed, "q", _Embedder(), top_k=2)
    assert first == second
    assert [hit["path"] for hit in first] == ["docs/a.py", "docs/b.py"]
    assert first[0]["cosine_score"] == pytest.approx(1.0)
    assert first[1]["cosine_score"] == pytest.approx(2**-0.5)


def test_failed_search_leaves_snapshot_unchanged(tmp_path: Path) -> None:
    indexed = _indexed(tmp_path)
    broken = _map_chunk(indexed, 0, _drop_vector)
    nodes_before = dict(broken.nodes())
    edges_before = dict(broken.edges())
    with pytest.raises(ValueError, match="incomplete"):
        search(broken, "q", _Embedder(), top_k=1)
    assert dict(broken.nodes()) == nodes_before
    assert dict(broken.edges()) == edges_before


# --- reranker output validation ----------------------------------------------


def test_search_rejects_invalid_reranker_indices(tmp_path: Path) -> None:
    indexed = _indexed(tmp_path)
    bad_orders = [
        [0, 0],
        [0, 2],
        [-1, 1],
        [0],
        [0, 1, 0],
        [0.0, 1.0],
        [True, 1],
        [0, "1"],
        "01",
        None,
    ]
    for order in bad_orders:
        with pytest.raises(ValueError, match="reranker"):
            search(
                indexed,
                "q",
                _Embedder(),
                top_k=2,
                reranker=_Reranker(order),
            )


def test_search_applies_valid_rerank_permutation(tmp_path: Path) -> None:
    indexed = _indexed(tmp_path)
    reranker = _Reranker([1, 0])
    hits = search(indexed, "q", _Embedder(), top_k=2, reranker=reranker)
    assert [hit["path"] for hit in hits] == ["docs/b.py", "docs/a.py"]
    assert hits[0]["cosine_score"] == pytest.approx(2**-0.5)
    assert hits[1]["cosine_score"] == pytest.approx(1.0)
    assert reranker.calls == [("q", ["alpha chunk", "beta chunk"], 2)]


# --- CLI failure reporting ----------------------------------------------------


def test_cli_query_failure_preserves_snapshot_artifact(
    tmp_path: Path,
) -> None:
    view, _root = _snapshot_view(tmp_path, chunks=CHUNKS)
    indexed = attach_embeddings(view, _Embedder())
    broken = _map_chunk(indexed, 0, _drop_vector)
    store = RelateStore()
    target = tmp_path / "broken.rl"
    store.publish(GraphSnapshot.from_graph(broken), SnapshotTarget(target))
    before = target.read_bytes()

    def _embedder_factory(*_args: object, **_kwargs: object) -> _Embedder:
        return _Embedder()

    with pytest.raises(ValueError, match="incomplete"):
        retrieval_cli.main(
            ["query", "--base", str(target), "q"],
            graph_store=store,
            embedder_factory=_embedder_factory,
        )
    assert target.read_bytes() == before


# --- symbol lookup ------------------------------------------------------------


def _lookup_view(root: str = "/checkout-one") -> GraphView:
    def fn(name: str, qname: str, rel: str, line: int) -> tuple[NodeKey, Node]:
        path = f"{root}/{rel}"
        return symbol_key("Function", name, path, line, 0), Node(
            frozenset({"Function"}),
            {
                "name": name,
                "qualified_name": qname,
                "path": path,
                "relative_path": rel,
                "line_number": line,
            },
        )

    nodes: dict[NodeKey, Node] = dict(
        [
            fn("alpha", "pkg.a.alpha", "pkg/a.py", 1),
            fn("alpha", "pkg.b.alpha", "pkg/b.py", 2),
            fn("target_x", "pkg.c.target_x", "pkg/c.py", 3),
            fn("target", "pkg.d.target", "pkg/d.py", 4),
            fn("legacy", "pkg.e.legacy", "pkg/e.py", 9),
        ]
    )
    # A node without relative_path still matches on its absolute path.
    legacy_key = symbol_key("Function", "bare", "/elsewhere/bare.py", 5, 0)
    nodes[legacy_key] = Node(
        frozenset({"Function"}),
        {"name": "bare", "path": "/elsewhere/bare.py", "line_number": 5},
    )
    ext_key = ("ExternalFunction", "ext.helper")
    nodes[ext_key] = Node(
        frozenset({"ExternalFunction"}),
        {"name": "helper", "qualified_name": "ext.helper"},
    )
    return GraphView.from_records(nodes, {})


def test_exact_name_matches_rank_before_substring_matches() -> None:
    view = _lookup_view()
    result = lookup_symbols(view, "target")
    # pkg/c.py sorts before pkg/d.py, so without the exact-match tier the
    # substring-only "target_x" candidate would lead.
    assert [c.display_name for c in result] == ["target", "target_x"]
    assert [c.match_tier for c in result] == [0, 1]

    qualified = find_symbols(view, "pkg.a.alpha")
    assert qualified.status == "unique"
    assert qualified.candidate == qualified.candidates[0]
    assert qualified.candidates[0].match_tier == 0


def test_relative_path_matching_and_checkout_dir_isolation() -> None:
    view = _lookup_view()
    rel = lookup_symbols(view, "pkg/b.py")
    assert [c.display_name for c in rel] == ["alpha"]
    assert rel[0].line_number == 2

    # The absolute checkout directory is not searchable when relative_path
    # exists, so relocating the checkout cannot flood results with noise.
    assert lookup_symbols(view, "checkout-one") == ()
    assert lookup_symbols(view, "elsewhere") != ()  # absolute fallback works

    # Same-named symbols in different files remain distinct ambiguous keys.
    both = lookup_symbols(view, "alpha")
    assert len(both) == 2
    assert len({c.key for c in both}) == 2
    assert {c.line_number for c in both} == {1, 2}
    assert find_symbols(view, "alpha").status == "ambiguous"


def test_relocated_graph_preserves_relative_path_lookup() -> None:
    first = _lookup_view("/checkout-one")
    second = _lookup_view("/checkout-two")
    for view, noise in ((first, "checkout-one"), (second, "checkout-two")):
        hits = lookup_symbols(view, "pkg/b.py")
        assert [c.display_name for c in hits] == ["alpha"]
        assert [c.line_number for c in hits] == [2]
        assert lookup_symbols(view, noise) == ()


def test_empty_term_matches_scope_and_filters_apply() -> None:
    view = _lookup_view()
    everything = lookup_symbols(view, "")
    names = {c.display_name for c in everything}
    assert {"alpha", "target_x", "target", "legacy", "bare"} <= names
    assert "helper" not in names

    functions = lookup_symbols(view, "", label="Function")
    assert {c.display_name for c in functions} == {
        "alpha",
        "target_x",
        "target",
        "legacy",
        "bare",
    }
    externals = lookup_symbols(view, "", external=True)
    assert [c.display_name for c in externals] == ["helper"]
    assert find_symbols(view, "", label="Function").status == "ambiguous"


def test_relocated_published_snapshot_preserves_lookup_and_node_key_traversal(
    tmp_path: Path,
) -> None:
    root = "/checkout-one"
    target_key = symbol_key("Function", "alpha", f"{root}/pkg/a.py", 1, 0)
    other_key = symbol_key("Function", "alpha", f"{root}/pkg/b.py", 2, 0)
    callee_a = symbol_key("Function", "callee_a", f"{root}/pkg/a.py", 10, 0)
    callee_b = symbol_key("Function", "callee_b", f"{root}/pkg/b.py", 20, 0)
    rev_key: NodeKey = ("ReflexRevision", "rev-1")
    nodes: dict[NodeKey, Node] = {
        rev_key: Node(
            frozenset({"ReflexRevision"}),
            {
                "revision": REVISION,
                "root": root,
                "source_fingerprint": "fp-1",
                "runtime_status": "clean",
            },
        ),
        target_key: Node(
            frozenset({"Function"}),
            {
                "name": "alpha",
                "qualified_name": "pkg.a.alpha",
                "path": f"{root}/pkg/a.py",
                "relative_path": "pkg/a.py",
                "line_number": 1,
            },
        ),
        other_key: Node(
            frozenset({"Function"}),
            {
                "name": "alpha",
                "qualified_name": "pkg.b.alpha",
                "path": f"{root}/pkg/b.py",
                "relative_path": "pkg/b.py",
                "line_number": 2,
            },
        ),
        callee_a: Node(
            frozenset({"Function"}),
            {
                "name": "callee_a",
                "path": f"{root}/pkg/a.py",
                "relative_path": "pkg/a.py",
                "line_number": 10,
            },
        ),
        callee_b: Node(
            frozenset({"Function"}),
            {
                "name": "callee_b",
                "path": f"{root}/pkg/b.py",
                "relative_path": "pkg/b.py",
                "line_number": 20,
            },
        ),
    }
    edges: dict[EdgeKey, Edge] = {
        ("CALLS", target_key, callee_a): Edge("CALLS", target_key, callee_a, {}),
        ("CALLS", other_key, callee_b): Edge("CALLS", other_key, callee_b, {}),
    }
    view = GraphView.from_records(nodes, edges)
    store = RelateStore()
    published_at = tmp_path / "checkout-one-snap.rl"
    store.publish(GraphSnapshot.from_graph(view), SnapshotTarget(published_at))

    # Relocate the published snapshot artifact and reopen under a new path.
    relocated = tmp_path / "relocated" / "snap.rl"
    relocated.parent.mkdir()
    relocated.write_bytes(published_at.read_bytes())
    reopened = store.open(store.reference_for_path(relocated))

    # Checkout substring does not drown lookup, and exact ambiguous names retain distinct keys.
    assert lookup_symbols(reopened, "checkout-one") == ()
    both = lookup_symbols(reopened, "alpha")
    assert [c.key for c in both] == [target_key, other_key]

    # Traversal from the selected NodeKey follows only that symbol's edges.
    second_traversal = traverse(reopened, both[1].key, direction="out", depth=1)
    assert second_traversal.reached == (callee_b,)


def test_lookup_is_deterministic() -> None:
    view = _lookup_view()
    assert lookup_symbols(view, "a") == lookup_symbols(view, "a")
    assert find_symbols(view, "target").candidates == lookup_symbols(view, "target")
