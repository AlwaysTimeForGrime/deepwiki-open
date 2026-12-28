"""Slice 2: working-graph stages, typed results, and Relate snapshot store."""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import override

import pytest

from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.evidence.analyzers import bind_analyzer_evidence
from cerberus_bench.reflex.model.evidence import EvidenceBatch
from cerberus_bench.reflex.ports.analyzers import SourceSnapshot
from cerberus_bench.reflex.app.pipeline.runner import (
    run_parallel,
    run_sequential,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.canonical import normalize_view
from cerberus_bench.reflex.model.graph.changes import DeleteNode, SetProp, UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import (
    Edge,
    EdgeKey,
    Node,
    NodeKey,
    file_key,
    repo_key,
    symbol_key,
)
from cerberus_bench.reflex.model.graph.snapshot import (
    GraphSnapshot,
    SnapshotRef,
    SnapshotTarget,
)
from cerberus_bench.reflex.model.graph.revision import GraphRevision, revision_from_nodes
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
    rollup_manifests,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.graph.store import (
    GraphStore,
    SnapshotUnavailableError,
    StaleSnapshotError,
    UnstampedSnapshotError,
)
from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol, Stage
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index


class _Stage(Stage):
    def __init__(
        self,
        manifest: StageManifest,
        body: Callable[[GraphReadProtocol, StageContext], StageResult],
    ) -> None:
        self.manifest = manifest
        self.body = body
        self.calls = 0

    @override
    def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
        self.calls += 1
        return self.body(graph, context)


def _node(name: str, line: int = 1) -> tuple[NodeKey, UpsertNode]:
    key: NodeKey = ("Function", name, "/repo/a.py", line, 1)
    return key, UpsertNode(
        key,
        frozenset({"Function"}),
        {
            "name": name,
            "path": "/repo/a.py",
            "line_number": line,
            "occurrence_index": 1,
        },
    )


def _base_graph() -> tuple[GraphView, NodeKey]:
    key, op = _node("base")
    return GraphView.empty().apply(op), key


def test_graph_reads_isolate_maps_and_property_values() -> None:
    key, upsert = _node("base")
    source_tags = ["original"]
    edge_key = ("CALLS", key, key, "first")
    source = GraphView.from_records(
        {key: Node(upsert.labels, dict(upsert.props))},
        {edge_key: Edge("CALLS", key, key, {"tags": source_tags})},
    )
    view = source.apply(SetProp(key, "tags", source_tags))
    maps = view.materialize()
    sibling = view.fork()
    source_tags.append("external")
    for records in maps:
        assert not isinstance(records, MutableMapping)
    node_tags = view.nodes()[key].props["tags"]
    assert isinstance(node_tags, list)
    node_tags.append("node reader")
    edge_tags = view.edges()[edge_key].props["tags"]
    assert isinstance(edge_tags, list)
    edge_tags.append("edge reader")
    assert view.nodes()[key].props["tags"] == ["original"]
    assert sibling.nodes()[key].props["tags"] == ["original"]
    assert sibling.edges()[edge_key].props["tags"] == ["original"]


def test_checkpoint_preserves_detach_order_and_edge_identities() -> None:
    left, left_op = _node("left", 1)
    right, right_op = _node("right", 2)
    first = UpsertEdge(("CALLS", left, right, "one"), "CALLS", left, right, {})
    second = UpsertEdge(("CALLS", left, right, "two"), "CALLS", left, right, {})
    loop = UpsertEdge(("CALLS", right, right, "self"), "CALLS", right, right, {})
    inputs = (left_op, right_op, first, second, loop)
    updates = (DeleteNode(right), right_op, second, SetProp(right, "restored", True))
    cached = GraphView.empty().apply(*inputs)
    assert set(cached.edges()) == {first.key, second.key, loop.key}
    result = cached.apply(*updates)
    uncached = GraphView.empty().apply(*inputs, *updates)
    assert result.materialize() == uncached.materialize()
    assert result.ops_since(cached) == updates
    assert tuple(result.edges()) == (second.key,)
    assert result.nodes()[right].props["restored"] is True
    assert set(cached.edges()) == {first.key, second.key, loop.key}


# --- stage runner semantics --------------------------------------------------


def test_stages_get_stable_input_and_sequential_stages_see_prior_changes() -> None:
    base, base_key = _base_graph()
    base_nodes = set(base.nodes())
    base_norm = normalize_view(base)
    context = StageContext(root=Path("/repo"))

    observed: dict[str, set[NodeKey]] = {}
    new_key, new_op = _node("added", 2)

    def first(graph: GraphReadProtocol, _ctx: StageContext) -> StageResult:
        observed["first"] = set(graph.nodes())
        assert normalize_view(graph) == base_norm
        return StageResult(
            ops=(new_op, SetProp(base_key, "stage_a", True)),
            meta={"stage.a": {"ok": True}},
        )

    def second(graph: GraphReadProtocol, _ctx: StageContext) -> StageResult:
        observed["second"] = set(graph.nodes())
        assert new_key in graph.nodes()
        assert graph.nodes()[base_key].props["stage_a"] is True
        return StageResult(
            ops=(SetProp(new_key, "stage_b", True),),
            meta={"stage.b": {"ok": True}},
        )

    stages = [
        _Stage(
            StageManifest(
                name="a",
                needs=frozenset({"seed"}),
                produces=frozenset({"a"}),
                writes=frozenset(
                    {
                        WriteClaim.for_node("Function"),
                        WriteClaim("prop", frozenset({"Function"}), "stage_a"),
                    }
                ),
                meta_keys=frozenset({"stage.a"}),
            ),
            first,
        ),
        _Stage(
            StageManifest(
                name="b",
                needs=frozenset({"a"}),
                produces=frozenset({"b"}),
                writes=frozenset(
                    {WriteClaim("prop", frozenset({"Function"}), "stage_b")}
                ),
                meta_keys=frozenset({"stage.b"}),
            ),
            second,
        ),
    ]

    result, timings = run_sequential(base, stages, context)

    assert observed["first"] == base_nodes
    assert observed["second"] == base_nodes | {new_key}
    assert set(base.nodes()) == base_nodes
    assert base.nodes()[base_key].props.get("stage_a") is None
    assert normalize_view(base) == base_norm
    assert base.meta == {}
    assert list(result.meta) == ["stage.a", "stage.b"]
    assert result.nodes()[base_key].props["stage_a"] is True
    assert result.nodes()[new_key].props["stage_b"] is True
    assert set(timings) == {"a", "b"}


def test_parallel_stages_share_input_and_merge_in_declared_order() -> None:
    base, base_key = _base_graph()
    base = base.apply(SetProp(base_key, "tags", ["original"]))
    base_norm = normalize_view(base)
    # Give the runner a pending operation after the reference read.
    base = base.apply(SetProp(base_key, "tags", ["original"]))
    context = StageContext(root=Path("/repo"))
    barrier = threading.Barrier(2)
    second_done = threading.Event()
    seen: dict[str, set[NodeKey]] = {}
    key_a, op_a = _node("part_a", 3)
    key_b, op_b = _node("part_b", 4)

    def stage_a(graph: GraphReadProtocol, _ctx: StageContext) -> StageResult:
        barrier.wait(timeout=10)
        assert second_done.wait(timeout=10)
        seen["a"] = set(graph.nodes())
        assert graph.nodes()[base_key].props["tags"] == ["original"]
        return StageResult(ops=(op_a,), meta={"stage.a": 1})

    def stage_b(graph: GraphReadProtocol, _ctx: StageContext) -> StageResult:
        barrier.wait(timeout=10)
        seen["b"] = set(graph.nodes())
        tags = graph.nodes()[base_key].props["tags"]
        assert isinstance(tags, list)
        tags.append("sibling write")
        second_done.set()
        return StageResult(ops=(op_b,), meta={"stage.b": 2})

    result, _timings = run_parallel(
        base,
        [
            _Stage(
                StageManifest(
                    name="a",
                    needs=frozenset({"seed"}),
                    produces=frozenset({"a"}),
                    meta_keys=frozenset({"stage.a"}),
                ),
                stage_a,
            ),
            _Stage(
                StageManifest(
                    name="b",
                    needs=frozenset({"seed"}),
                    produces=frozenset({"b"}),
                    meta_keys=frozenset({"stage.b"}),
                ),
                stage_b,
            ),
        ],
        context,
    )

    assert seen["a"] == seen["b"] == set(base.nodes())
    assert normalize_view(base) == base_norm
    assert base.meta == {}
    assert list(result.meta) == ["stage.a", "stage.b"]
    # Both members completed before composition; declared order still controls
    # materialized insertion order.
    materialized = list(result.nodes())
    assert materialized.index(key_a) < materialized.index(key_b)


def test_undeclared_metadata_is_rejected_without_changing_input() -> None:
    base, _base_key = _base_graph()
    before = normalize_view(base)
    key, op = _node("declared", 2)

    def _bad_body(_g: GraphReadProtocol, _c: StageContext) -> StageResult:
        return StageResult(ops=(op,), meta={"stage.ok": 1, "stage.extra": 2})

    stage = _Stage(
        StageManifest(
            name="bad",
            needs=frozenset({"seed"}),
            produces=frozenset({"bad"}),
            meta_keys=frozenset({"stage.ok"}),
        ),
        _bad_body,
    )

    with pytest.raises(ValueError, match="undeclared metadata"):
        run_sequential(base, [stage], StageContext(root=Path("/repo")))
    with pytest.raises(ValueError, match="undeclared metadata"):
        run_parallel(base, [stage], StageContext(root=Path("/repo")))

    assert key not in base.nodes()
    assert normalize_view(base) == before
    assert base.meta == {}


def test_duplicate_metadata_ownership_rejected_in_both_modes() -> None:
    base, _base_key = _base_graph()

    def _shared_body(_g: GraphReadProtocol, _c: StageContext) -> StageResult:
        return StageResult(meta={"shared": 1})

    first = _Stage(
        StageManifest(name="first", meta_keys=frozenset({"shared"})),
        _shared_body,
    )
    second = _Stage(
        StageManifest(name="second", meta_keys=frozenset({"shared"})),
        _shared_body,
    )
    for runner in (run_sequential, run_parallel):
        with pytest.raises(ValueError, match="duplicate metadata ownership"):
            runner(base, [first, second], StageContext(root=Path("/repo")))
    assert first.calls == 0
    assert second.calls == 0


def test_parallel_requires_inputs_and_rejects_declared_write_conflicts() -> None:
    base, _base_key = _base_graph()
    context = StageContext(root=Path("/repo"))
    called = {"left": 0, "right": 0}

    def body(name: str) -> Callable[[GraphReadProtocol, StageContext], StageResult]:
        def run(_g: GraphReadProtocol, _c: StageContext) -> StageResult:
            called[name] += 1
            return StageResult(meta={name: 1})

        return run

    conflict_left = _Stage(
        StageManifest(
            name="left",
            needs=frozenset({"seed"}),
            produces=frozenset({"left"}),
            writes=frozenset({WriteClaim.for_edge("CALLS")}),
            meta_keys=frozenset({"left"}),
        ),
        body("left"),
    )
    conflict_right = _Stage(
        StageManifest(
            name="right",
            needs=frozenset({"seed"}),
            produces=frozenset({"right"}),
            writes=frozenset({WriteClaim("edge", frozenset({"CALLS"}))}),
            meta_keys=frozenset({"right"}),
        ),
        body("right"),
    )
    with pytest.raises(ValueError, match="conflict"):
        run_parallel(base, [conflict_left, conflict_right], context)
    assert called == {"left": 0, "right": 0}

    needs_missing = _Stage(
        StageManifest(
            name="needs_missing",
            needs=frozenset({"not_a_seed"}),
            produces=frozenset({"x"}),
            meta_keys=frozenset({"x"}),
        ),
        body("left"),
    )
    with pytest.raises(ValueError, match="missing inputs"):
        run_parallel(base, [needs_missing], context)

    intra = _Stage(
        StageManifest(
            name="intra",
            needs=frozenset({"left"}),
            produces=frozenset({"intra"}),
            meta_keys=frozenset({"intra"}),
        ),
        body("left"),
    )
    with pytest.raises(ValueError, match="in-batch"):
        run_parallel(base, [intra, conflict_left], context)
    assert called == {"left": 0, "right": 0}


def test_failed_parallel_stage_leaves_input_graph_and_metadata_untouched() -> None:
    base, _base_key = _base_graph()
    base_nodes = set(base.nodes())
    before = normalize_view(base)
    base.meta["prior"] = "keep"
    good_done = threading.Event()
    key, op = _node("should_not_appear", 5)

    def good(_g: GraphReadProtocol, _c: StageContext) -> StageResult:
        good_done.set()
        return StageResult(ops=(op,), meta={"stage.good": 1})

    def bad(_g: GraphReadProtocol, _c: StageContext) -> StageResult:
        assert good_done.wait(timeout=10)
        raise RuntimeError("parallel stage exploded")

    stages = [
        _Stage(
            StageManifest(
                name="good",
                needs=frozenset({"seed"}),
                produces=frozenset({"good"}),
                meta_keys=frozenset({"stage.good"}),
            ),
            good,
        ),
        _Stage(
            StageManifest(
                name="bad",
                needs=frozenset({"seed"}),
                produces=frozenset({"bad"}),
                meta_keys=frozenset({"stage.bad"}),
            ),
            bad,
        ),
    ]

    with pytest.raises(RuntimeError, match="exploded"):
        run_parallel(base, stages, StageContext(root=Path("/repo")))

    assert key not in base.nodes()
    assert set(base.nodes()) == base_nodes
    assert normalize_view(base) == before
    assert base.meta == {"prior": "keep"}


def test_nested_manifest_rollup_computes_needs_and_union_metadata() -> None:
    leaf_a = StageManifest(
        name="a",
        needs=frozenset({"seed"}),
        produces=frozenset({"a"}),
        writes=frozenset({WriteClaim("prop", frozenset({"Function"}), "end_line")}),
        meta_keys=frozenset({"a"}),
    )
    leaf_b = StageManifest(
        name="b",
        needs=frozenset({"a", "scip_index"}),
        produces=frozenset({"b"}),
        writes=frozenset({WriteClaim.for_edge("CALLS")}),
        meta_keys=frozenset({"b"}),
    )
    seq = rollup_manifests("seq", [leaf_a, leaf_b], mode="sequence")
    assert seq.needs == frozenset({"seed", "scip_index"})
    assert seq.produces == frozenset({"a", "b"})
    assert seq.writes == frozenset(
        {
            WriteClaim("prop", frozenset({"Function"}), "end_line"),
            WriteClaim.for_edge("CALLS"),
        }
    )
    assert seq.meta_keys == frozenset({"a", "b"})

    leaf_c = StageManifest(
        name="c",
        needs=frozenset({"b", "seed"}),
        produces=frozenset({"c"}),
        writes=frozenset({WriteClaim.for_node("ExternalClass")}),
        meta_keys=frozenset({"c"}),
    )
    outer = StageManifest.sequence("outer", [seq, leaf_c])
    assert outer.needs == frozenset({"seed", "scip_index"})
    assert outer.produces == frozenset({"a", "b", "c"})
    assert outer.meta_keys == frozenset({"a", "b", "c"})

    par = StageManifest.parallel(
        "par",
        [
            StageManifest(name="p", needs=frozenset({"seed"}), produces=frozenset({"p"}), meta_keys=frozenset({"p"})),
            StageManifest(name="q", needs=frozenset({"seed", "setup"}), produces=frozenset({"q"}), meta_keys=frozenset({"q"})),
        ],
    )
    assert par.needs == frozenset({"seed", "setup"})
    assert par.produces == frozenset({"p", "q"})
    assert par.meta_keys == frozenset({"p", "q"})

    consumer = StageManifest(
        name="r",
        needs=frozenset({"p", "q"}),
        produces=frozenset({"r"}),
        meta_keys=frozenset({"r"}),
    )
    nested = rollup_manifests("nested", [par, consumer], mode="sequence")
    assert nested.needs == frozenset({"seed", "setup"})
    assert nested.produces == frozenset({"p", "q", "r"})

    duplicate = StageManifest(name="dup", meta_keys=frozenset({"a"}))
    with pytest.raises(ValueError, match="duplicate metadata ownership"):
        rollup_manifests("bad", [leaf_a, duplicate], mode="sequence")


# --- Relate snapshot store ---------------------------------------------------


def _snapshot(revision: str = "rev-1") -> GraphSnapshot:
    root = "/repo"
    repo = repo_key(root)
    path = f"{root}/a.py"
    file_node_key = file_key(path)
    fn = symbol_key("Function", "helper", path, 1, 1)
    nodes: dict[NodeKey, Node] = {
        repo: Node(frozenset({"Repository"}), {"path": root, "name": "repo", "is_dependency": False}),
        file_node_key: Node(
            frozenset({"File"}),
            {
                "path": path,
                "name": "a.py",
                "relative_path": "a.py",
                "language": "python",
                "is_dependency": False,
            },
        ),
        fn: Node(
            frozenset({"Function"}),
            {
                "name": "helper",
                "path": path,
                "line_number": 1,
                "end_line": 2,
                "occurrence_index": 1,
                "lang": "python",
                "is_dependency": False,
            },
        ),
        ("ReflexRevision", revision): Node(
            frozenset({"ReflexRevision"}),
            {
                "revision": revision,
                "root": root,
                "source_fingerprint": f"fp-{revision}",
                "runtime_status": "pending",
            },
        ),
    }
    edges: dict[EdgeKey, Edge] = {
        ("CONTAINS", repo, file_node_key): Edge("CONTAINS", repo, file_node_key, {}),
        ("CONTAINS", file_node_key, fn): Edge("CONTAINS", file_node_key, fn, {}),
    }
    return GraphSnapshot(nodes=nodes, edges=edges, base_revision=revision_from_nodes(nodes))


def test_store_publish_reopen_exposes_base_revision_and_records(tmp_path: Path) -> None:
    store = RelateStore()
    snapshot = _snapshot("rev-1")
    target = tmp_path / "graph.rl"

    ref = store.publish(snapshot, SnapshotTarget(target))

    assert target.is_file()
    assert ref.target == SnapshotTarget(target)
    assert ref.artifact_id
    reader = store.open(ref)
    assert isinstance(reader, GraphReader)
    assert reader.base_revision() == snapshot.base_revision
    assert normalize_view(reader) == normalize_view(snapshot)
    repo = repo_key("/repo")
    assert [edge.type for edge in reader.outgoing(repo)] == ["CONTAINS"]
    sub = reader.subgraph([repo], depth=1)
    assert sub.base_revision == snapshot.base_revision
    assert repo in sub.nodes
    assert file_key("/repo/a.py") in sub.nodes


def test_store_rejects_unstamped_snapshot_before_writing(tmp_path: Path) -> None:
    store = RelateStore()
    target = tmp_path / "graph.rl"
    target.write_bytes(b"existing")
    unstamped = GraphSnapshot.from_graph(GraphView.empty())

    with pytest.raises(UnstampedSnapshotError):
        store.publish(unstamped, SnapshotTarget(target))

    assert target.read_bytes() == b"existing"
    assert [path.name for path in tmp_path.iterdir()] == ["graph.rl"]


def test_stale_reference_cannot_open_replacement(tmp_path: Path) -> None:
    store = RelateStore()
    target = tmp_path / "graph.rl"
    first = _snapshot("rev-1")
    second = _snapshot("rev-2")

    ref1 = store.publish(first, SnapshotTarget(target))
    reader_before = store.open(ref1)
    ref2 = store.publish(second, SnapshotTarget(target))

    assert ref1.artifact_id != ref2.artifact_id
    with pytest.raises(StaleSnapshotError):
        store.open(ref1)
    reopened = store.open(ref2)
    assert reopened.base_revision() == second.base_revision
    assert normalize_view(reopened) == normalize_view(second)
    # A reader already opened over the old artifact stays stable.
    assert reader_before.base_revision() == first.base_revision

    target.unlink()
    with pytest.raises(SnapshotUnavailableError):
        store.open(ref2)


def test_publish_reference_identifies_own_artifact_during_replace_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = RelateStore()
    target = tmp_path / "graph.rl"
    first = _snapshot("rev-a")
    second = _snapshot("rev-b")

    # Materialize the competing publisher's artifact before racing publication.
    other = tmp_path / "other.rl"
    store.publish(second, SnapshotTarget(other))
    replacement = other.read_bytes()

    original_replace = os.replace
    captured: dict[str, bytes] = {}
    raced = {"count": 0}

    def racing_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        dst_path = Path(dst)
        if dst_path == target:
            captured["first_artifact"] = Path(src).read_bytes()
        original_replace(src, dst)
        if dst_path == target and raced["count"] == 0:
            raced["count"] += 1
            # A second publisher atomically replaces the destination between
            # the first publisher's replace and its return.
            original_replace(other, target)

    monkeypatch.setattr(os, "replace", racing_replace)

    ref = store.publish(first, SnapshotTarget(target))

    assert raced["count"] == 1
    assert ref.artifact_id == hashlib.sha256(captured["first_artifact"]).hexdigest()
    assert target.read_bytes() == replacement
    with pytest.raises(StaleSnapshotError):
        store.open(ref)


def test_publication_failure_preserves_existing_target_and_reference(tmp_path: Path) -> None:
    store = RelateStore()
    target = tmp_path / "graph.rl"
    good = _snapshot("rev-1")
    ref = store.publish(good, SnapshotTarget(target))
    original = target.read_bytes()

    root = "/repo"
    repo = repo_key(root)
    broken_nodes = dict(good.nodes)
    broken_edges = dict(good.edges)
    missing: NodeKey = ("Function", "missing", f"{root}/missing.py", 1, 1)
    start = symbol_key("Function", "helper", f"{root}/a.py", 1, 1)
    broken_edges[("CALLS", start, missing)] = Edge("CALLS", start, missing, {})
    broken = GraphSnapshot(
        nodes=broken_nodes,
        edges=broken_edges,
        base_revision=good.base_revision,
    )

    with pytest.raises(ValueError, match="missing node"):
        store.publish(broken, SnapshotTarget(target))

    assert target.read_bytes() == original
    reopened = store.open(ref)
    assert normalize_view(reopened) == normalize_view(good)
    assert reopened.base_revision() == good.base_revision
    assert repo in reopened.nodes()


class _RecordingStore(GraphStore):
    def __init__(self) -> None:
        self.inner = RelateStore()
        self.published: list[tuple[GraphSnapshot, SnapshotTarget]] = []
        self.refs: list[SnapshotRef] = []

    @override
    def publish(self, snapshot: GraphSnapshot, target: SnapshotTarget) -> SnapshotRef:
        self.published.append((snapshot, target))
        ref = self.inner.publish(snapshot, target)
        self.refs.append(ref)
        return ref

    @override
    def open(self, reference: SnapshotRef) -> GraphReader:
        return self.inner.open(reference)


def test_build_publishes_stamped_snapshot_through_store_and_reopens(
    tmp_path: Path,
) -> None:
    root = FIXTURE.resolve()
    index = tmp_path / "index.scip"
    write_index(index, make_index(root))
    script = tmp_path / "lsp.json"
    script.write_text("{}", encoding="utf-8")
    target = tmp_path / "base.rl"
    measure = tmp_path / "measure.json"
    store = _RecordingStore()

    status = pipeline.main(
        [
            "--root",
            str(root),
            "--scip",
            str(index),
            "--lsp-script",
            str(script),
            "--target",
            str(target),
            "--measure",
            str(measure),
        ],
        decoder=PyreflyScipDecoder(),
        graph_store=store,
    )

    assert status == 0
    assert len(store.published) == 1
    snapshot, published_target = store.published[0]
    assert published_target == SnapshotTarget(target)
    assert snapshot.base_revision is not None
    ref = store.refs[0]
    reader = store.open(ref)
    assert reader.base_revision() == snapshot.base_revision
    assert normalize_view(reader) == normalize_view(snapshot)
    report = json.loads(measure.read_text(encoding="utf-8"))
    assert report["revision"] == snapshot.base_revision.revision


def test_evidence_binding_rejects_unstamped_snapshot_before_binding() -> None:
    source = SourceSnapshot(project="fixture", files=(), source_fingerprint="fp")
    batch = EvidenceBatch(
        artifact_identity="artifact",
        source_fingerprint="fp",
        endpoints=(),
        claims=(),
        coverage={},
        diagnostics={},
    )
    unstamped = GraphView.empty()
    with pytest.raises(ValueError, match="unstamped"):
        bind_analyzer_evidence(unstamped, "rev-1", source, batch)

    class _UnstampedReader(GraphView):
        @override
        def base_revision(self) -> GraphRevision | None:
            return None

    reader = _UnstampedReader.from_records({}, {})
    with pytest.raises(ValueError, match="unstamped"):
        bind_analyzer_evidence(reader, "rev-1", source, batch)


def test_stamped_store_reader_satisfies_evidence_base_revision_precondition(
    tmp_path: Path,
) -> None:
    store = RelateStore()
    snapshot = _snapshot("rev-1")
    assert snapshot.base_revision is not None
    reader = store.open(store.publish(snapshot, SnapshotTarget(tmp_path / "graph.rl")))
    source = SourceSnapshot(
        project="fixture",
        files=(),
        source_fingerprint=snapshot.base_revision.source_fingerprint,
    )
    bound = bind_analyzer_evidence(
        reader,
        snapshot.base_revision.revision,
        source,
        EvidenceBatch(
            artifact_identity="artifact",
            source_fingerprint=source.source_fingerprint,
            endpoints=(),
            claims=(),
            coverage={},
            diagnostics={},
            base_revision=snapshot.base_revision.revision,
        ),
    )
    assert bound.revision == snapshot.base_revision.revision
