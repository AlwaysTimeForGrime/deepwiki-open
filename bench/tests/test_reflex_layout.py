"""Contract checks for layout enrichment and web export."""

import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.app.pipeline.runner import run_sequential
from cerberus_bench.reflex.app.pipeline.stages.derive_layout import DeriveLayout
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.layout import main
from cerberus_bench.reflex.model.graph.layout import layout_input_fingerprint, stored_layout
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, Node, NodeKey
from cerberus_bench.reflex.model.graph.revision import GraphRevision
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot, SnapshotTarget
from cerberus_bench.reflex.model.pipeline.stage import StageContext, WriteClaim
from cerberus_bench.reflex.ports.pipeline.layout import LayoutResult

_WEB = Path(__file__).resolve().parents[2] / "reflex-web"
_REVISION = ("ReflexRevision", "base")


def _graph(
    *, reverse: bool = False, mutate: bool = False, remove_parallel: bool = False,
) -> GraphSnapshot:
    keys = [("File", f"{name}.py") for name in "abcdef"]
    nodes: dict[NodeKey, Node] = {
        key: Node(frozenset({"File"}), {"path": key[1], "pagerank": 0.25})
        for key in keys
    }
    if mutate:
        original = nodes[keys[0]]
        nodes[keys[0]] = Node(original.labels, {**original.props, "reflex_purpose": "new"})
    nodes[_REVISION] = Node(frozenset({"ReflexRevision"}), {"revision": "base"})
    pairs = [(0, 1), (0, 0), (2, 3)]
    if not remove_parallel:
        pairs.append((0, 1))
    edges: dict[EdgeKey, Edge] = {
        ("CALLS", keys[a], keys[b], index): Edge(
            "CALLS", keys[a], keys[b], {"line_number": index}
        )
        for index, (a, b) in enumerate(pairs)
    }
    if reverse:
        nodes = dict(reversed(list(nodes.items())))
        edges = dict(reversed(list(edges.items())))
    return GraphSnapshot(nodes, edges, GraphRevision("base", "", ""))


def _command(*args: str | Path, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", *map(str, args)], cwd=cwd,
        capture_output=True, text=True, check=False, timeout=60,
    )


def test_layout_fingerprint_tracks_contents_and_ignores_scan_order() -> None:
    fingerprint = layout_input_fingerprint(_graph())
    assert fingerprint == layout_input_fingerprint(_graph(reverse=True))
    assert fingerprint != layout_input_fingerprint(_graph(mutate=True))
    assert fingerprint != layout_input_fingerprint(_graph(remove_parallel=True))


def test_layout_manifest_requires_stamped_input_and_claims_only_properties(tmp_path: Path) -> None:
    graph = GraphView.empty()

    def never_run(vertex_count: int, edges: object) -> LayoutResult:
        raise AssertionError("layout engine should not run before validating its input")

    labels = frozenset({"File", "ReflexRevision"})
    stage = DeriveLayout(never_run, labels)
    assert stage.manifest.produces == {"layout"}
    assert stage.manifest.writes == {
        WriteClaim.for_prop(labels, "viz_x"),
        WriteClaim.for_prop(labels, "viz_y"),
        WriteClaim.for_prop("ReflexRevision", "viz_layout"),
    }
    context = StageContext(tmp_path)
    with pytest.raises(ValueError, match="missing inputs.*stamped_graph"):
        run_sequential(graph, [stage], context)
    with pytest.raises(ValueError, match="one ReflexRevision"):
        run_sequential(graph, [stage], context, available=frozenset({"stamped_graph"}))


def test_layout_reopens_and_repeats_across_processes(tmp_path: Path) -> None:
    store = RelateStore()
    targets = [tmp_path / f"layout-{index}.rl" for index in range(3)]
    sources = [tmp_path / f"base-{index}.rl" for index in range(2)]
    for index, source in enumerate(sources):
        store.publish(_graph(reverse=bool(index)), SnapshotTarget(source))
    original = sources[0].read_bytes()
    for source, target in zip([*sources, targets[0]], targets, strict=True):
        done = _command("-m", "cerberus_bench.reflex.layout", "--base", source, "--target", target)
        assert done.returncode == 0, done.stderr
        assert "layout" in json.loads(done.stdout)["stages"]
    assert sources[0].read_bytes() == original

    first, second, repeated = [store.open(store.reference_for_path(path)) for path in targets]
    coordinates = stored_layout(first)
    assert coordinates == stored_layout(second) == stored_layout(repeated)
    assert all(math.isfinite(value) for coord in coordinates.values() for value in coord)
    assert len(set(coordinates.values())) == len(first.nodes())
    source = store.open(store.reference_for_path(sources[0]))
    assert first.base_revision() == source.base_revision()
    # Relate edge ordinals are local to a read. Compare the logical multiset.
    assert layout_input_fingerprint(first) == layout_input_fingerprint(source)
    stamp = first.nodes()[_REVISION].props["viz_layout"]
    assert stamp == repeated.nodes()[_REVISION].props["viz_layout"]
    assert isinstance(stamp, str)
    assert json.loads(stamp)["input_fingerprint"] == layout_input_fingerprint(source)

    with pytest.raises(SystemExit, match="2"):
        main(["--base", str(sources[0]), "--target", str(sources[0])])
    assert sources[0].read_bytes() == original


@pytest.mark.skipif(not (_WEB / "scripts/export_graph.py").is_file(), reason="reflex-web checkout absent")
def test_web_export_rejects_stale_layout_before_touching_outputs(tmp_path: Path) -> None:
    store = RelateStore()
    base, layout, stale = (tmp_path / f"{stem}.rl" for stem in ("base", "layout", "stale"))
    store.publish(_graph(), SnapshotTarget(base))
    assert main(["--base", str(base), "--target", str(layout)]) == 0
    out = tmp_path / "graph.json"
    script = _WEB / "scripts/export_graph.py"
    exported = _command(script, "--snapshot", layout, "--out", out, cwd=_WEB)
    assert exported.returncode == 0, exported.stderr
    graph = json.loads(out.read_text(encoding="utf-8"))
    assert len(graph["nodes"]) == 7
    assert len(graph["edges"]) == 4
    assert [node["key"] for node in graph["nodes"]] == list(map(str, range(7)))
    assert all(
        0 <= int(edge[endpoint]) < len(graph["nodes"])
        for edge in graph["edges"] for endpoint in ("source", "target")
    )
    paths = [node["path"] for node in graph["nodes"]]
    assert Counter(
        (paths[int(edge["source"])], paths[int(edge["target"])]) for edge in graph["edges"]
    ) == {("a.py", "a.py"): 1, ("a.py", "b.py"): 2, ("c.py", "d.py"): 1}
    manifest = tmp_path / "snapshots.json"
    previous = out.read_bytes(), manifest.read_bytes()
    collision = _command(script, "--snapshot", layout, "--out", manifest, cwd=_WEB)
    assert collision.returncode != 0 and "separate from the snapshot manifest" in collision.stderr
    assert (out.read_bytes(), manifest.read_bytes()) == previous
    valid = store.open(store.reference_for_path(layout))
    nodes = dict(valid.nodes())
    key = ("File", "a.py")
    old = nodes[key]
    nodes[key] = Node(old.labels, {**old.props, "reflex_purpose": "changed"})
    store.publish(GraphSnapshot(nodes, valid.edges(), valid.base_revision()), SnapshotTarget(stale))
    bad = _command(script, "--snapshot", stale, "--out", out, cwd=_WEB)
    assert bad.returncode != 0 and "stale layout" in bad.stderr
    assert (out.read_bytes(), manifest.read_bytes()) == previous
    regenerated = tmp_path / "regenerated.rl"
    assert main(["--base", str(stale), "--target", str(regenerated)]) == 0
    recovered = _command(script, "--snapshot", regenerated, "--out", out, cwd=_WEB)
    assert recovered.returncode == 0, recovered.stderr
