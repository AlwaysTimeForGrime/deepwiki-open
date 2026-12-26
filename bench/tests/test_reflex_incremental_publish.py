"""Incremental Relate publication preserves logical graph and artifact identity."""

from collections.abc import Sequence
from pathlib import Path
from typing import override

import pytest
import relate

from cerberus_bench.reflex.adapters.relate.patch import patch_snapshot
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.cli import retrieve
from cerberus_bench.reflex.model.graph.canonical import normalize_view
from cerberus_bench.reflex.model.graph.changes import RemoveProp, SetProp, UpsertNode
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, Node, NodeKey
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot, SnapshotRef, SnapshotTarget
from cerberus_bench.reflex.ports.graph.store import StaleSnapshotError

_FILE: NodeKey = ("File", "a.py")
_OTHER: NodeKey = ("File", "b.py")
_STAMP: NodeKey = ("ReflexRevision", "revision")
_CHUNK: NodeKey = ("Chunk", "a.py", 0)


def _base(store: RelateStore, path: Path) -> SnapshotRef:
    edge_key: EdgeKey = ("CALLS", _FILE, _OTHER, 0)
    graph = GraphView.from_records({
        _FILE: Node(frozenset({"File"}), {"path": "a.py", "old": "value", "keep": True}),
        _OTHER: Node(frozenset({"File"}), {"path": "b.py"}),
        _STAMP: Node(frozenset({"ReflexRevision"}), {"revision": "revision"}),
        _CHUNK: Node(frozenset({"Chunk"}), {"path": "a.py", "chunk_index": 0, "text": "sample"}),
    }, {edge_key: Edge("CALLS", _FILE, _OTHER, {"col": 1})})
    return store.publish(GraphSnapshot.from_graph(graph), SnapshotTarget(path))


class TrackingStore(RelateStore):
    def __init__(self) -> None:
        self.full_count = 0

    @override
    def publish(self, snapshot: GraphSnapshot, target: SnapshotTarget) -> SnapshotRef:
        self.full_count += 1
        return super().publish(snapshot, target)


def test_property_patch_matches_full_publish_and_preserves_source(tmp_path: Path) -> None:
    store = TrackingStore()
    source = _base(store, tmp_path / "base.rl")
    before = source.target.path.read_bytes()
    graph = GraphView.from_reader(store.open(source))
    expected = GraphSnapshot.from_graph(graph.apply(
        SetProp(_FILE, "new", [1, 2]), RemoveProp(_FILE, "old"),
        SetProp(_FILE, "typed", 1), SetProp(_FILE, "typed", 1.0),
    ))
    ref = store.publish_derived(source, expected, SnapshotTarget(tmp_path / "patched.rl"))
    assert store.full_count == 1
    reopened = store.open(ref)
    assert ref.artifact_id != source.artifact_id
    assert source.target.path.read_bytes() == before
    assert reopened.base_revision() == expected.base_revision
    assert normalize_view(reopened) == normalize_view(expected)
    assert "old" not in reopened.nodes()[_FILE].props
    assert reopened.nodes()[_FILE].props["keep"] is True
    full = store.publish_derived(
        source, expected, SnapshotTarget(tmp_path / "full.rl"), full=True,
    )
    assert store.full_count == 2
    assert normalize_view(store.open(full)) == normalize_view(reopened)
    noop = store.publish_derived(ref, expected, SnapshotTarget(tmp_path / "unchanged.rl"))
    assert noop.artifact_id == ref.artifact_id and store.full_count == 2


def test_structural_derived_graph_routes_to_full_publish(tmp_path: Path) -> None:
    store = TrackingStore()
    source = _base(store, tmp_path / "base.rl")
    reader = GraphView.from_reader(store.open(source))
    expected = GraphSnapshot.from_graph(reader.apply(
        UpsertNode(("File", "new.py"), frozenset({"File"}), {"path": "new.py"}),
    ))
    ref = store.publish_derived(source, expected, SnapshotTarget(tmp_path / "updated.rl"))
    assert store.full_count == 2
    assert normalize_view(store.open(ref)) == normalize_view(expected)


def test_retrieval_uses_patch_and_honors_full_flag(tmp_path: Path) -> None:
    class Embedder:
        provider = "fixture"
        model = "fixture-2d"

        def embed_documents(self, documents: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in documents]

    def factory(*args: object, **kwargs: object) -> Embedder:
        return Embedder()

    store = TrackingStore()
    source = _base(store, tmp_path / "base.rl")
    args = ["index", "--base", str(source.target.path)]
    patched = tmp_path / "indexed.rl"
    rebuilt = tmp_path / "full-indexed.rl"
    assert retrieve.main([*args, "--target", str(patched)], graph_store=store, embedder_factory=factory) == 0
    assert store.full_count == 1
    assert retrieve.main(
        [*args, "--target", str(rebuilt), "--full"], graph_store=store, embedder_factory=factory,
    ) == 0
    assert store.full_count == 2
    indexed = store.open(store.reference_for_path(patched))
    assert indexed.nodes()[_CHUNK].props["semantic_vector"] == [1.0, 0.0]
    assert normalize_view(indexed) == normalize_view(store.open(store.reference_for_path(rebuilt)))


def test_patch_validates_identity_and_version_before_replacing_target(tmp_path: Path) -> None:
    store = RelateStore()
    source = _base(store, tmp_path / "base.rl")
    target = SnapshotTarget(tmp_path / "target.rl")
    target.path.write_bytes(b"previous")
    for ops, message in (
        ([SetProp(("File", "missing.py"), "x", 1)], "matched no node"),
        ([SetProp(_FILE, "path", "new.py")], "change graph identity"),
        ([UpsertNode(_FILE, frozenset({"File"}), {"path": "a.py"})], "unsupported"),
    ):
        with pytest.raises(ValueError, match=message):
            patch_snapshot(source, target, ops)
        assert target.path.read_bytes() == b"previous"
    with pytest.raises(ValueError, match="separate"):
        patch_snapshot(source, source.target, [SetProp(_FILE, "x", 1)])

    db = relate.connect(str(source.target.path))
    try:
        db.execute("CREATE (:File {path: 'a.py'})").consume()
    finally:
        db.close()
    with pytest.raises(StaleSnapshotError):
        patch_snapshot(source, target, [SetProp(_FILE, "x", 1)])
    duplicate = store.reference_for_path(source.target)
    with pytest.raises(ValueError, match="duplicate graph identity"):
        patch_snapshot(duplicate, target, [SetProp(_FILE, "x", 1)])
    assert target.path.read_bytes() == b"previous"
