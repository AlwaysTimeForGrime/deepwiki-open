"""Slice 6: graph-native chunks stage parity, rechunk, and DeleteNode."""

from __future__ import annotations

from collections.abc import Iterable
import json
import shutil
from pathlib import Path
from typing import override

import pytest

from cerberus_bench.reflex import chunks as chunks_mod
from cerberus_bench.reflex import (
    external_scip,
    pipeline,
    publish,
    references,
    stubresolve,
)
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.pipeline.runner import (
    SEED_ARTIFACTS,
    run_parallel,
    run_sequential,
)
from cerberus_bench.reflex.app.pipeline.seed import seed_view
from cerberus_bench.reflex.app.pipeline.stages import (
    DeriveCallShapes,
    DeriveChunks,
    DeriveSpans,
    EnrichInheritance,
    ExtractParams,
    InferCallEdges,
    ResolveExternalCalls,
    ResolveImports,
    derive_chunks as chunks_stage,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.model.graph.changes import (
    DeleteNode,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import NodeKey, prop_int, prop_str
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol, Stage
from cerberus_bench.reflex.publish import read_view, write_view
from support.relate_legacy import connect_legacy_relate
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index

_CHUNKS_AVAILABLE = SEED_ARTIFACTS | {"calls", "external", "spans"}
_PREFIX_STAGES = (external_scip, stubresolve, references)


def _copy_fixture(dest: Path) -> Path:
    shutil.copytree(FIXTURE, dest, ignore=shutil.ignore_patterns("__pycache__"))
    return dest.resolve()


def _pre_chunks_view(tmp_path: Path, root: Path) -> GraphView:
    """Build the exact pipeline state immediately before the chunks writer."""
    scip = tmp_path / "index.scip"
    write_index(scip, make_index(root))
    lsp = tmp_path / "lsp.json"
    lsp.write_text(json.dumps({"functions": {}}), encoding="utf-8")
    index = PyreflyScipDecoder().decode(scip, expected_root=root)
    seed = seed_view(index, root)
    ctx = StageContext(root=root, scip=index)
    local_stages = [
        DeriveSpans(),
        InferCallEdges(),
        EnrichInheritance(),
        ResolveImports(),
        ExtractParams(),
        ResolveExternalCalls(lsp_factory=lambda: ScriptedLsp(lsp)),
    ]
    view, _timings = run_sequential(seed, local_stages, ctx)
    root_args = ["--root", str(root)]
    scip_args = ["--scip", str(scip)]
    with connect_legacy_relate(":memory:") as driver:
        write_view(view, driver)
        for stage in _PREFIX_STAGES:
            status = stage.main(
                [*root_args, *scip_args, "--write"], graph_driver=driver
            )
            assert status == 0
        view = read_view(driver)
    view, _timings = run_sequential(
        view,
        [DeriveCallShapes()],
        StageContext(root=root),
        available=SEED_ARTIFACTS | {"calls", "external", "external_scip"},
    )
    return view


def _native_chunks(view: GraphView, root: Path, budget: int = 800) -> GraphView:
    stage = DeriveChunks(budget=budget)
    result, _timings = run_sequential(
        view, [stage], StageContext(root=root), available=_CHUNKS_AVAILABLE
    )
    return result


def _legacy_chunks(view: GraphView, root: Path, budget: int = 800) -> GraphView:
    with connect_legacy_relate(":memory:") as driver:
        write_view(view, driver)
        status = chunks_mod.main(
            ["--root", str(root), "--budget", str(budget), "--write"],
            graph_driver=driver,
        )
        assert status == 0
        return read_view(driver)


def test_derive_chunks_matches_legacy_writer(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path / "src")
    view = _pre_chunks_view(tmp_path, root)

    reference = _legacy_chunks(view, root)
    result = _native_chunks(view, root)

    assert publish.normalize_view(result) == publish.normalize_view(reference)
    chunks = {
        key: node
        for key, node in result.nodes().items()
        if "Chunk" in node.labels
    }
    assert chunks
    for node in chunks.values():
        assert node.props["budget_unit"] == "non_whitespace_chars"
        assert "function_lines" in node.props
        assert "purity" in node.props
        assert node.props["relative_path"]
    links = [
        edge for edge in result.edges().values() if edge.type == "CHUNK_OF"
    ]
    assert links
    assert all("overlap_lines" in edge.props for edge in links)


def test_rechunk_reconciles_stale_keys_and_relinks(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path / "src")
    view = _pre_chunks_view(tmp_path, root)

    driver = connect_legacy_relate(":memory:")
    try:
        # Phase 1: both implementations chunk the untouched fixture.
        write_view(view, driver)
        assert (
            chunks_mod.main(["--root", str(root), "--write"], graph_driver=driver)
            == 0
        )
        reference1 = read_view(driver)
        native1 = _native_chunks(view, root)
        assert publish.normalize_view(native1) == publish.normalize_view(reference1)

        # Shrink alpha.py and empty gamma.py: stale tail keys must be deleted,
        # retained chunks relinked/rescored, and gamma's chunks go to zero.
        (root / "alpha.py").write_text("x = 1\n", encoding="utf-8")
        (root / "gamma.py").write_text("", encoding="utf-8")

        # Phase 2: legacy continues on the same store; native on its own view.
        assert (
            chunks_mod.main(["--root", str(root), "--write"], graph_driver=driver)
            == 0
        )
        reference2 = read_view(driver)
        native2 = _native_chunks(native1, root)
        assert publish.normalize_view(native2) == publish.normalize_view(reference2)
    finally:
        driver.close()

    alpha_posix = (root / "alpha.py").resolve().as_posix()
    gamma_posix = (root / "gamma.py").resolve().as_posix()
    beta_posix = (root / "beta.py").resolve().as_posix()
    remaining = {
        (prop_str(node, "path"), prop_int(node, "chunk_index"))
        for node in native2.nodes().values()
        if "Chunk" in node.labels
    }
    alpha_chunks = sorted(index for path, index in remaining if path == alpha_posix)
    gamma_chunks = [index for path, index in remaining if path == gamma_posix]
    assert alpha_chunks == list(range(len(alpha_chunks)))
    assert gamma_chunks == []
    # beta.py was untouched: its chunks survive rechunking.
    assert any(path == beta_posix for path, _index in remaining)
    meta = native2.meta["chunks"]
    assert isinstance(meta, dict)
    assert meta["deleted"] > 0
    assert meta["files"] == 3


def _tiny_root(tmp_path: Path) -> tuple[Path, str]:
    root = (tmp_path / "proj").resolve()
    root.mkdir()
    (root / "a.py").write_text(
        "def f():\n    return 1\n\n\ndef g():\n    return f()\n",
        encoding="utf-8",
    )
    # b.py has no File node in the seeded view: rows are derived for it but
    # no Chunk/CONTAINS is written, matching the legacy MATCH semantics.
    (root / "b.py").write_text("y = 2\n", encoding="utf-8")
    return root, (root / "a.py").resolve().as_posix()


def _seeded_view(root: Path, file_path: str) -> GraphView:
    file_key = ("File", file_path)
    func_key = ("Function", "f", file_path, 1, 0)
    return GraphView.empty().apply(
        UpsertNode(
            file_key,
            frozenset({"File"}),
            {"path": file_path, "name": "a.py", "language": "python"},
        ),
        UpsertNode(
            func_key,
            frozenset({"Function"}),
            {
                "name": "f",
                "path": file_path,
                "line_number": 1,
                "end_line": 2,
            },
        ),
    )


def test_stage_preserves_foreign_chunks_and_scores_all_chunks(tmp_path: Path) -> None:
    root, file_path = _tiny_root(tmp_path)
    foreign_chunk = ("Chunk", "/elsewhere/x.py", 0)
    foreign_func = ("Function", "h", "/elsewhere/x.py", 1, 0)
    stale_chunk = ("Chunk", file_path, 99)
    rechunked_chunk = ("Chunk", file_path, 0)
    view = _seeded_view(root, file_path).apply(
        # A chunk under a different root keeps its node and CHUNK_OF link.
        UpsertNode(
            foreign_chunk,
            frozenset({"Chunk"}),
            {
                "path": "/elsewhere/x.py",
                "chunk_index": 0,
                "start_line": 1,
                "end_line": 5,
            },
        ),
        UpsertNode(
            foreign_func,
            frozenset({"Function"}),
            {
                "name": "h",
                "path": "/elsewhere/x.py",
                "line_number": 1,
                "end_line": 5,
            },
        ),
        UpsertEdge(
            ("foreign-link",),
            "CHUNK_OF",
            foreign_chunk,
            foreign_func,
            {"overlap_lines": 5},
        ),
        # Stale keys under the root: index 99 is not fresh -> deleted; index 0
        # is rechunked so the fresh chunk overwrites its stored props.
        UpsertNode(
            stale_chunk,
            frozenset({"Chunk"}),
            {
                "path": file_path,
                "chunk_index": 99,
                "start_line": 1,
                "end_line": 6,
            },
        ),
        UpsertNode(
            rechunked_chunk,
            frozenset({"Chunk"}),
            {
                "path": file_path,
                "chunk_index": 0,
                "start_line": 1,
                "end_line": 6,
                "variant": "stale",
            },
        ),
        UpsertEdge(
            ("stale-link",),
            "CHUNK_OF",
            rechunked_chunk,
            ("Function", "f", file_path, 1, 0),
            {"overlap_lines": 2},
        ),
    )

    result = _native_chunks(view, root)
    nodes, edges = result.materialize()

    assert foreign_chunk in nodes
    foreign_props = nodes[foreign_chunk].props
    assert foreign_props["budget_unit"] == "non_whitespace_chars"
    assert "function_lines" in foreign_props and "purity" in foreign_props
    # The foreign link was out of the root-scoped delete and re-merged.
    foreign_links = [
        edge
        for edge in edges.values()
        if edge.type == "CHUNK_OF"
        and edge.start == foreign_chunk
        and edge.end == foreign_func
    ]
    assert len(foreign_links) == 1
    assert foreign_links[0].props["overlap_lines"] == 5

    assert stale_chunk not in nodes
    # The rechunked file's old index-0 chunk was replaced by fresh props.
    assert rechunked_chunk in nodes
    assert nodes[rechunked_chunk].props["variant"] != "stale"
    assert nodes[rechunked_chunk].props["relative_path"] == "a.py"
    assert ("stale-link",) not in edges
    # b.py has no File node, so no Chunk was created for it.
    b_posix = (root / "b.py").resolve().as_posix()
    assert not any(
        "Chunk" in node.labels and node.props.get("path") == b_posix
        for node in nodes.values()
    )


def test_repeating_the_stage_adds_no_duplicate_chunks_or_links(tmp_path: Path) -> None:
    root, file_path = _tiny_root(tmp_path)
    view = _seeded_view(root, file_path)
    once = _native_chunks(view, root)
    twice = _native_chunks(once, root)
    assert publish.normalize_view(twice) == publish.normalize_view(once)
    nodes, edges = twice.materialize()
    chunk_keys = [key for key, node in nodes.items() if "Chunk" in node.labels]
    link_keys = [
        key for key, edge in edges.items() if edge.type == "CHUNK_OF"
    ]
    assert len(chunk_keys) == len(set(chunk_keys))
    assert len(link_keys) == len(set(link_keys))


def test_delete_node_is_a_no_op_for_missing_keys() -> None:
    view = GraphView.empty().apply(
        UpsertNode(("N", 1), frozenset({"T"}), {"v": 1}),
        DeleteNode(("N", 999)),
    )
    nodes, edges = view.materialize()
    assert ("N", 1) in nodes
    assert not edges


def test_delete_node_detaches_all_incident_edges() -> None:
    labels = frozenset({"T"})
    a, b, c = ("N", 1), ("N", 2), ("N", 3)
    view = GraphView.empty().apply(
        UpsertNode(a, labels, {}),
        UpsertNode(b, labels, {}),
        UpsertNode(c, labels, {}),
        UpsertEdge(("self",), "E", a, a, {}),
        UpsertEdge(("ab-1",), "E", a, b, {}),
        UpsertEdge(("ab-2",), "E", a, b, {}),
        UpsertEdge(("bc",), "E", b, c, {}),
        DeleteNode(a),
    )
    nodes, edges = view.materialize()
    assert a not in nodes
    assert set(edges) == {("bc",)}


def test_delete_node_is_visible_to_later_ops_in_batch() -> None:
    labels = frozenset({"T"})
    a = ("N", 1)
    view = GraphView.empty().apply(
        UpsertNode(a, labels, {"v": 1}),
        DeleteNode(a),
        SetProp(a, "v", 2),
    )
    nodes, _edges = view.materialize()
    assert a not in nodes
    # A later upsert recreates the node without resurrecting old edges.
    view = GraphView.empty().apply(
        UpsertNode(a, labels, {"v": 1}),
        UpsertEdge(("e",), "E", a, a, {}),
        DeleteNode(a),
        UpsertNode(a, labels, {"v": 3}),
    )
    nodes, edges = view.materialize()
    assert nodes[a].props["v"] == 3
    assert not edges


class _StubStage(Stage):
    """Minimal stage returning a fixed result for runner validation tests."""

    def __init__(
        self, name: str, result: StageResult, writes: Iterable[WriteClaim] = ()
    ) -> None:
        self.manifest = StageManifest(
            name=name,
            produces=frozenset({name}),
            writes=frozenset(writes),
        )
        self._result = result

    @override
    def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
        return self._result


def _delete_fixture() -> tuple[GraphView, NodeKey, NodeKey, NodeKey]:
    labels = frozenset({"T"})
    doomed, kept, other = ("N", 1), ("N", 2), ("N", 3)
    view = GraphView.empty().apply(
        UpsertNode(doomed, labels, {}),
        UpsertNode(kept, labels, {}),
        UpsertNode(other, labels, {}),
        UpsertEdge(("keep-edge",), "E", kept, other, {}),
    )
    return view, doomed, kept, other


def test_parallel_rejects_incident_edge_write_before_applying() -> None:
    view, doomed, kept, _other = _delete_fixture()
    deleter = _StubStage(
        "deleter",
        StageResult(ops=(DeleteNode(doomed),)),
        writes=(WriteClaim.for_node("T"),),
    )
    writer = _StubStage(
        "writer",
        StageResult(
            ops=(UpsertEdge(("new-edge",), "E", doomed, kept, {}),)
        ),
        writes=(WriteClaim.for_edge("E"),),
    )
    # The claims look disjoint (node vs edge), but the edge is incident to the
    # deleted node — exactly what claims cannot express.
    with pytest.raises(ValueError, match="DeleteNode conflicts"):
        run_parallel(view, [deleter, writer], StageContext(root=Path(".")))


def test_parallel_rejects_rewrite_of_deleted_node() -> None:
    view, doomed, _kept, _other = _delete_fixture()
    deleter = _StubStage("deleter", StageResult(ops=(DeleteNode(doomed),)))
    rewriter = _StubStage(
        "rewriter",
        StageResult(ops=(UpsertNode(doomed, frozenset({"T"}), {"v": 1}),)),
    )
    with pytest.raises(ValueError, match="DeleteNode conflicts"):
        run_parallel(view, [deleter, rewriter], StageContext(root=Path(".")))


def test_parallel_allows_delete_with_distant_writes() -> None:
    view, doomed, kept, other = _delete_fixture()
    deleter = _StubStage("deleter", StageResult(ops=(DeleteNode(doomed),)))
    writer = _StubStage(
        "writer",
        StageResult(
            ops=(
                UpsertEdge(("extra",), "E", kept, other, {"w": 1}),
                UpsertNode(("N", 4), frozenset({"T"}), {}),
                DeleteNode(("N", 999)),  # missing key: harmless
            )
        ),
    )
    result, _timings = run_parallel(
        view, [deleter, writer], StageContext(root=Path("."))
    )
    nodes, edges = result.materialize()
    assert doomed not in nodes
    assert ("extra",) in edges
    assert ("keep-edge",) in edges
    assert ("N", 4) in nodes


def test_sequential_run_keeps_delete_ordering_semantics() -> None:
    view, doomed, kept, _other = _delete_fixture()
    deleter = _StubStage("deleter", StageResult(ops=(DeleteNode(doomed),)))
    writer = _StubStage(
        "writer",
        StageResult(ops=(UpsertEdge(("late",), "E", doomed, kept, {}),)),
    )
    # Sequential stages apply in order: the edge write lands after the delete.
    result, _timings = run_sequential(
        view,
        [deleter, writer],
        StageContext(root=Path(".")),
    )
    nodes, edges = result.materialize()
    assert doomed not in nodes
    assert ("late",) in edges


def test_source_read_failure_is_a_stage_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, file_path = _tiny_root(tmp_path)
    view = _seeded_view(root, file_path)

    def boom(_root):
        raise OSError("unreadable source")

    monkeypatch.setattr(chunks_stage, "iter_python_files", boom)
    stage = DeriveChunks()
    with pytest.raises(OSError, match="unreadable source"):
        run_sequential(
            view,
            [stage],
            StageContext(root=root),
            available=_CHUNKS_AVAILABLE,
        )


def _publish_args(tmp_path: Path) -> tuple[list[str], Path]:
    root = FIXTURE.resolve()
    scip = tmp_path / "index.scip"
    write_index(scip, make_index(root))
    script = tmp_path / "lsp.json"
    script.write_text(json.dumps({"functions": {}}), encoding="utf-8")
    target = tmp_path / "base.rl"
    target.write_bytes(b"existing snapshot")
    return [
        "--root", str(root),
        "--scip", str(scip),
        "--lsp-script", str(script),
        "--target", str(target),
    ], target


def test_chunks_stage_failure_leaves_target_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args, target = _publish_args(tmp_path)

    def boom(_root):
        raise RuntimeError("source read failed")

    monkeypatch.setattr(chunks_stage, "iter_python_files", boom)
    with pytest.raises(RuntimeError, match="source read failed"):
        pipeline.main(
            args,
            decoder=PyreflyScipDecoder(),
            graph_store=RelateStore(),
        )
    assert target.read_bytes() == b"existing snapshot"
