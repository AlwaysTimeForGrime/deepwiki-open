"""Slice 3: published-snapshot exploration, symbol lookup, and traversal."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path
from typing import Any, override

import pytest

from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex.adapters.relate import publish
from cerberus_bench.reflex.adapters.relate.store import (
    RelateStore,
    reference_for_path,
)
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.exploration.symbols import (
    find_symbols,
    lookup_symbols,
)
from cerberus_bench.reflex.app.exploration.traversal import (
    TraversalEdge,
    traverse,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.cli import inspect as inspect_cli
from cerberus_bench.reflex.app.evaluation import pinned_comparison_inputs
from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
from cerberus_bench.reflex.model.graph.changes import UpsertNode
from cerberus_bench.reflex.model.graph.records import (
    Edge,
    EdgeKey,
    Node,
    NodeKey,
    external_key,
    file_key,
    repo_key,
    symbol_key,
)
from cerberus_bench.reflex.model.graph.revision import revision_from_nodes
from cerberus_bench.reflex.model.graph.snapshot import (
    GraphSnapshot,
    SnapshotRef,
    SnapshotTarget,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.graph.store import (
    GraphStore,
    SnapshotUnavailableError,
    StaleSnapshotError,
    UnstampedSnapshotError,
)
from test_reflex_pilot_local import FIXTURE


# --- symbol lookup -----------------------------------------------------------


def _symbol_view() -> tuple[GraphView, dict[str, NodeKey]]:
    root = "/repo"
    keys: dict[str, NodeKey] = {
        "helper_a": symbol_key("Function", "helper", f"{root}/alpha.py", 4, 0),
        "helper_a_dup": symbol_key("Function", "helper", f"{root}/alpha.py", 4, 1),
        "helper_b": symbol_key("Function", "helper", f"{root}/beta.py", 7, 0),
        "caller": symbol_key("Function", "caller", f"{root}/alpha.py", 10, 0),
        "base": symbol_key("Class", "Base", f"{root}/beta.py", 12, 0),
        "external_fn": external_key("json.dumps"),
        "external_cls": ("ExternalClass", "diskcache.core.Cache"),
        "file_alpha": file_key(f"{root}/alpha.py"),
        "file_beta": file_key(f"{root}/beta.py"),
    }
    nodes: dict[NodeKey, Node] = {}

    def add(key: NodeKey, label: str, **props: Any) -> None:
        nodes[key] = Node(frozenset({label}), props)

    add(keys["helper_a"], "Function", name="helper", path=f"{root}/alpha.py", line_number=4)
    add(keys["helper_a_dup"], "Function", name="helper", path=f"{root}/alpha.py", line_number=4)
    add(keys["helper_b"], "Function", name="helper", path=f"{root}/beta.py", line_number=7)
    add(
        keys["caller"],
        "Function",
        name="caller",
        qualified_name="alpha.caller",
        path=f"{root}/alpha.py",
        line_number=10,
    )
    add(keys["base"], "Class", name="Base", path=f"{root}/beta.py", line_number=12)
    add(
        keys["external_fn"],
        "ExternalFunction",
        qualified_name="json.dumps",
        name="dumps",
    )
    add(
        keys["external_cls"],
        "ExternalClass",
        qualified_name="diskcache.core.Cache",
        name="diskcache.core.Cache",
    )
    add(keys["file_alpha"], "File", path=f"{root}/alpha.py")
    add(keys["file_beta"], "File", path=f"{root}/beta.py")
    return GraphView.from_records(nodes, {}), keys


def test_symbol_lookup_internal_filters_external_missing_and_ambiguous() -> None:
    view, keys = _symbol_view()

    missing = find_symbols(view, "does_not_exist")
    assert missing.status == "missing"
    assert missing.candidates == ()
    assert len(missing) == 0

    unique = find_symbols(view, "alpha.caller")
    assert unique.status == "unique"
    assert len(unique) == 1
    assert unique[0].key == keys["caller"]
    assert unique[0].node_key == keys["caller"]
    assert unique[0].display_name == "caller"
    assert "Function" in unique[0].labels
    assert unique[0].path == "/repo/alpha.py"
    assert unique[0].line_number == 10
    assert unique[0].location == "/repo/alpha.py:10"

    ambiguous = find_symbols(view, "helper")
    assert ambiguous.status == "ambiguous"
    candidate_keys = [candidate.key for candidate in ambiguous]
    assert candidate_keys == [
        candidate.key for candidate in lookup_symbols(view, "helper")
    ]
    assert len(candidate_keys) == 3
    assert len(set(candidate_keys)) == 3
    assert set(candidate_keys) == {
        keys["helper_a"],
        keys["helper_a_dup"],
        keys["helper_b"],
    }
    # Same display name and even same source location remain distinct by key.
    same_location = [
        candidate
        for candidate in ambiguous
        if candidate.path == "/repo/alpha.py" and candidate.line_number == 4
    ]
    assert {candidate.key for candidate in same_location} == {
        keys["helper_a"],
        keys["helper_a_dup"],
    }

    by_label = find_symbols(view, "helper", label="Function")
    assert by_label.status == "ambiguous"
    assert len(by_label) == 3
    assert find_symbols(view, "helper", label="Class").status == "missing"
    assert find_symbols(view, "Base", label="Class").candidates[0].key == keys["base"]
    assert find_symbols(view, "beta.py").status == "ambiguous"

    # Internal mode never returns external symbols; external mode is explicit.
    assert find_symbols(view, "dumps").status == "missing"
    external = find_symbols(view, "dumps", external=True)
    assert external.status == "unique"
    assert external.candidates[0].key == keys["external_fn"]
    assert "ExternalFunction" in external.candidates[0].labels
    assert external.candidates[0].display_name == "dumps"
    assert external.candidates[0].location is None

    external_class = find_symbols(view, "Cache", external=True, label="ExternalClass")
    assert external_class.status == "unique"
    assert external_class.candidates[0].key == keys["external_cls"]
    assert find_symbols(view, "helper", external=True).status == "missing"


# --- traversal ---------------------------------------------------------------


def _traversal_view() -> tuple[GraphView, dict[str, NodeKey]]:
    root = "/repo"
    keys: dict[str, NodeKey] = {
        "a": symbol_key("Function", "same", f"{root}/a.py", 1, 0),
        "b": symbol_key("Function", "same", f"{root}/b.py", 2, 0),
        "c": symbol_key("Function", "other", f"{root}/c.py", 3, 0),
        "d": symbol_key("Function", "tail", f"{root}/d.py", 4, 0),
    }
    nodes: dict[NodeKey, Node] = {
        keys["a"]: Node(frozenset({"Function"}), {"name": "same", "path": f"{root}/a.py", "line_number": 1}),
        keys["b"]: Node(frozenset({"Function"}), {"name": "same", "path": f"{root}/b.py", "line_number": 2}),
        keys["c"]: Node(frozenset({"Function"}), {"name": "other", "path": f"{root}/c.py", "line_number": 3}),
        keys["d"]: Node(frozenset({"Function"}), {"name": "tail", "path": f"{root}/d.py", "line_number": 4}),
    }
    edges: dict[EdgeKey, Edge] = {
        ("CALLS", keys["a"], keys["b"], 1, 2): Edge(
            "CALLS",
            keys["a"],
            keys["b"],
            {"line_number": 1, "call_col": 2, "source": "test", "custom": "first"},
        ),
        ("CALLS", keys["a"], keys["b"], 1, 9): Edge(
            "CALLS",
            keys["a"],
            keys["b"],
            {"line_number": 1, "call_col": 9, "source": "test", "custom": "second"},
        ),
        ("IMPORTS", keys["a"], keys["b"]): Edge(
            "IMPORTS", keys["a"], keys["b"], {"source": "ast-imports"}
        ),
        ("CALLS", keys["c"], keys["a"], 5, 2): Edge(
            "CALLS", keys["c"], keys["a"], {"line_number": 5, "call_col": 2, "source": "test"}
        ),
        ("CALLS", keys["b"], keys["c"], 7, 3): Edge(
            "CALLS", keys["b"], keys["c"], {"line_number": 7, "call_col": 3}
        ),
        ("CALLS", keys["b"], keys["d"], 8, 4): Edge(
            "CALLS", keys["b"], keys["d"], {"line_number": 8, "call_col": 4}
        ),
    }
    return GraphView.from_records(nodes, edges), keys


def test_traversal_directions_types_depth_cycles_and_parallel_edges() -> None:
    view, keys = _traversal_view()
    start = keys["a"]

    outgoing = traverse(view, start, direction="out", types={"CALLS"}, depth=1)
    assert all(isinstance(edge, TraversalEdge) for edge in outgoing.edges)
    assert {edge.key for edge in outgoing.edges} == {
        ("CALLS", keys["a"], keys["b"], 1, 2),
        ("CALLS", keys["a"], keys["b"], 1, 9),
    }
    assert {edge.direction for edge in outgoing.edges} == {"out"}
    assert all(edge.type == "CALLS" for edge in outgoing.edges)
    assert outgoing.nodes == (keys["b"],)
    assert outgoing.reached == (keys["b"],)
    assert outgoing.label_summary == {"Function": 1}
    # Two distinct parallel edges survive despite identical displayed endpoints.
    assert len(outgoing.edges) == 2
    assert {edge.props["custom"] for edge in outgoing.edges} == {"first", "second"}

    incoming = traverse(view, start, direction="in", types={"CALLS"}, depth=1)
    assert {edge.key for edge in incoming.edges} == {
        ("CALLS", keys["c"], keys["a"], 5, 2)
    }
    assert {edge.direction for edge in incoming.edges} == {"in"}
    assert incoming.nodes == (keys["c"],)

    both = traverse(view, start, direction="both", types={"CALLS"}, depth=1)
    assert len(both.edges) == 3
    assert set(both.nodes) == {keys["b"], keys["c"]}
    assert both.label_summary == {"Function": 2}

    imports = traverse(view, start, direction="out", types={"IMPORTS"}, depth=1)
    assert [edge.key for edge in imports.edges] == [("IMPORTS", keys["a"], keys["b"])]
    assert {edge.type for edge in imports.edges} == {"IMPORTS"}

    depth_two = traverse(view, start, direction="out", types={"CALLS"}, depth=2)
    assert {edge.key for edge in depth_two.edges} == {
        ("CALLS", keys["a"], keys["b"], 1, 2),
        ("CALLS", keys["a"], keys["b"], 1, 9),
        ("CALLS", keys["b"], keys["c"], 7, 3),
        ("CALLS", keys["b"], keys["d"], 8, 4),
    }
    assert set(depth_two.nodes) == {keys["b"], keys["c"], keys["d"]}
    assert depth_two.label_summary == {"Function": 3}
    assert max(edge.depth for edge in depth_two.edges) == 2

    # Cycles terminate and include the closing C -> A edge once, without
    # revisiting A as a reached node.
    deep = traverse(view, start, direction="out", types={"CALLS"}, depth=10)
    assert {edge.key for edge in deep.edges} == {
        ("CALLS", keys["a"], keys["b"], 1, 2),
        ("CALLS", keys["a"], keys["b"], 1, 9),
        ("CALLS", keys["c"], keys["a"], 5, 2),
        ("CALLS", keys["b"], keys["c"], 7, 3),
        ("CALLS", keys["b"], keys["d"], 8, 4),
    }
    assert len(deep.edges) == 5
    assert set(deep.nodes) == {keys["b"], keys["c"], keys["d"]}
    assert deep.label_summary == {"Function": 3}
    assert deep == traverse(view, start, direction="out", types={"CALLS"}, depth=10)

    empty_depth = traverse(view, start, direction="out", types={"CALLS"}, depth=0)
    assert empty_depth.edges == ()
    assert empty_depth.nodes == ()
    assert empty_depth.label_summary == {}


def test_traversal_preserves_distinct_edge_keys_sharing_one_edge_instance() -> None:
    root = "/repo"
    a = symbol_key("Function", "start_node", f"{root}/a.py", 1, 0)
    b = symbol_key("Function", "mid_node", f"{root}/b.py", 2, 0)
    shared = Edge("CALLS", a, b, {"line_number": 1, "call_col": 3})
    key_one = ("CALLS", a, b, 1, 0)
    key_two = ("CALLS", a, b, 1, 1)
    view = GraphView.from_records(
        {
            a: Node(
                frozenset({"Function"}),
                {"name": "start_node", "path": f"{root}/a.py", "line_number": 1},
            ),
            b: Node(
                frozenset({"Function"}),
                {"name": "mid_node", "path": f"{root}/b.py", "line_number": 2},
            ),
        },
        {key_one: shared, key_two: shared},
    )

    result = traverse(view, a, direction="out", types={"CALLS"}, depth=1)

    assert len(result.edges) == 2
    assert {edge.key for edge in result.edges} == {key_one, key_two}
    assert all(edge.props == shared.props for edge in result.edges)
    assert result.nodes == (b,)
    assert result.label_summary == {"Function": 1}


# --- store reference operation and CLI inspection ---------------------------


def _stamped_snapshot(revision: str) -> GraphSnapshot:
    root = "/repo"
    repo = repo_key(root)
    path = f"{root}/target.py"
    fn = symbol_key("Function", "target", path, 1, 0)
    nodes: dict[NodeKey, Node] = {
        repo: Node(frozenset({"Repository"}), {"path": root, "name": "repo"}),
        file_key(path): Node(frozenset({"File"}), {"path": path, "relative_path": "target.py"}),
        fn: Node(
            frozenset({"Function"}),
            {"name": "target", "path": path, "line_number": 1, "occurrence_index": 0},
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
        ("CONTAINS", repo, file_key(path)): Edge("CONTAINS", repo, file_key(path), {})
    }
    return GraphSnapshot(nodes=nodes, edges=edges, base_revision=revision_from_nodes(nodes))


def test_reference_for_existing_artifact_and_stale_error_on_open(tmp_path: Path) -> None:
    store = RelateStore()
    target = tmp_path / "base.rl"
    other = tmp_path / "other.rl"
    store.publish(_stamped_snapshot("rev-a"), SnapshotTarget(target))
    store.publish(_stamped_snapshot("rev-b"), SnapshotTarget(other))

    expected_id = hashlib.sha256(target.read_bytes()).hexdigest()
    ref = store.reference_for_path(target)
    assert ref.target == SnapshotTarget(target)
    assert ref.artifact_id == expected_id
    assert reference_for_path(target) == ref
    opened = store.open(ref)
    opened_rev = opened.base_revision()
    assert opened_rev is not None
    assert opened_rev.revision == "rev-a"

    # Replace destination between obtaining the reference and opening it.
    replacement = other.read_bytes()
    target.write_bytes(replacement)
    with pytest.raises(StaleSnapshotError):
        store.open(ref)
    assert target.read_bytes() == replacement

    with pytest.raises(SnapshotUnavailableError):
        store.reference_for_path(tmp_path / "missing.rl")

    unstamped = tmp_path / "unstamped.rl"
    publish.publish_view(GraphView.empty().apply(UpsertNode(("File", "/repo/x.py"), frozenset({"File"}), {"path": "/repo/x.py"})), unstamped)
    unstamped_ref = store.reference_for_path(unstamped)
    with pytest.raises(UnstampedSnapshotError):
        store.open(unstamped_ref)


class _RecordingStore(GraphStore):
    def __init__(self, reader: GraphReader) -> None:
        self.reader = reader
        self.opens = 0

    @override
    def publish(self, snapshot: GraphSnapshot, target: SnapshotTarget) -> SnapshotRef:
        raise AssertionError("inspection must not publish")

    @override
    def reference_for_path(self, target: Path | str | SnapshotTarget) -> SnapshotRef:
        path = Path(target.path if isinstance(target, SnapshotTarget) else target)
        return SnapshotRef(target=SnapshotTarget(path), artifact_id="test-ref")

    @override
    def open(self, reference: SnapshotRef) -> GraphReader:
        self.opens += 1
        return self.reader


def test_cli_inspect_reuses_one_opened_reader_and_prints_snapshot_results(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    view, keys = _traversal_view()
    store = _RecordingStore(view)
    rc = inspect_cli.main(
        ["--base", str(tmp_path / "unused.rl"), "other", "--label", "Function", "--depth", "2"],
        graph_store=store,
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert store.opens == 1
    assert "other" in out
    assert "CALLS" in out
    assert "IMPORTS" in out
    assert "-- nodes within 2 hop(s), by label --" in out
    assert "Function: 3" in out
    assert str(keys["a"][1]) in out or "same" in out


def test_cli_inspect_multihop_rows_show_both_endpoints(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    root = "/repo"
    start_node = symbol_key("Function", "start_node", f"{root}/a.py", 1, 0)
    mid_node = symbol_key("Function", "mid_node", f"{root}/b.py", 2, 0)
    far_node = symbol_key("Function", "far_node", f"{root}/c.py", 3, 0)
    nodes: dict[NodeKey, Node] = {
        start_node: Node(
            frozenset({"Function"}),
            {"name": "start_node", "path": f"{root}/a.py", "line_number": 1},
        ),
        mid_node: Node(
            frozenset({"Function"}),
            {"name": "mid_node", "path": f"{root}/b.py", "line_number": 2},
        ),
        far_node: Node(
            frozenset({"Function"}),
            {"name": "far_node", "path": f"{root}/c.py", "line_number": 3},
        ),
    }
    edges: dict[EdgeKey, Edge] = {
        ("CALLS", start_node, mid_node, 0): Edge(
            "CALLS", start_node, mid_node, {"line_number": 1}
        ),
        ("CALLS", mid_node, far_node, 0): Edge(
            "CALLS", mid_node, far_node, {"line_number": 2}
        ),
        ("CALLS", far_node, start_node, 0): Edge(
            "CALLS", far_node, start_node, {"line_number": 3}
        ),
    }
    view = GraphView.from_records(nodes, edges)
    store = _RecordingStore(view)

    rc = inspect_cli.main(
        [
            "--base",
            str(tmp_path / "unused.rl"),
            "start_node",
            "--direction",
            "out",
            "--type",
            "CALLS",
            "--depth",
            "3",
        ],
        graph_store=store,
    )
    out = capsys.readouterr().out
    assert rc == 0
    rows = [line for line in out.splitlines() if "-[CALLS]->" in line]
    assert len(rows) == 3
    expected_pairs = (
        ("start_node", "mid_node"),
        ("mid_node", "far_node"),
        ("far_node", "start_node"),
    )
    for left, right in expected_pairs:
        assert any(left in row and right in row for row in rows), (left, right, rows)


def test_cli_inspect_pinned_workload_and_module_forwarder(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    workload = Path(__file__).parent / "fixtures" / "reflex_comparison_workload"
    inputs = pinned_comparison_inputs(
        workload, FIXTURE.resolve(), tmp_path / "inputs", decoder=PyreflyScipDecoder()
    )

    def _lsp_factory() -> ScriptedLsp:
        return ScriptedLsp(inputs.lsp_script)

    view, _ = pipeline.rebuild(
        inputs.root,
        inputs.index,
        _lsp_factory,
        parallel=False,
    )
    stamped, revision = pipeline.stamp_revision(view, inputs.root)
    target = tmp_path / "base.rl"
    store = RelateStore()
    store.publish(GraphSnapshot.from_graph(stamped), SnapshotTarget(target))

    rc = inspect_cli.main(["--base", str(target), "caller_one"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "caller_one" in out
    assert "CALLS" in out
    assert "helper" in out

    rc = inspect_cli.main(
        ["--base", str(target), "caller_one", "--direction", "out", "--type", "CALLS"]
    )
    out = capsys.readouterr().out
    assert rc == 0
    call_lines = [line for line in out.splitlines() if "-[CALLS]->" in line]
    assert len(call_lines) == 2
    assert all("helper" in line for line in call_lines)
    assert "IMPORTS" not in out

    rc = inspect_cli.main(
        ["--base", str(target), "caller_one", "--direction", "in", "--type", "CALLS"]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "caller_two" in out
    assert "CALLS" in out

    before = target.read_bytes()
    rc = inspect_cli.main(["--base", str(target), "no_such_symbol"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "no nodes matched" in out
    assert target.read_bytes() == before

    rc = inspect_cli.main(["--base", str(target), "--depth", "2", "caller_one"])
    first_out = capsys.readouterr().out
    rc2 = inspect_cli.main(["--base", str(target), "--depth", "2", "caller_one"])
    second_out = capsys.readouterr().out
    assert rc == 0 and rc2 == 0
    assert first_out == second_out
    assert "-- nodes within 2 hop(s), by label --" in first_out

    bench = Path(__file__).resolve().parents[1]
    forwarded = subprocess.run(
        [
            sys.executable,
            "-m",
            "cerberus_bench.reflex.inspect",
            "--base",
            str(target),
            "caller_one",
            "--direction",
            "out",
            "--type",
            "CALLS",
        ],
        cwd=bench,
        capture_output=True,
        text=True,
        check=False,
    )
    assert forwarded.returncode == 0, forwarded.stderr
    assert "CALLS" in forwarded.stdout
    assert "helper" in forwarded.stdout
    help_result = subprocess.run(
        [sys.executable, "-m", "cerberus_bench.reflex.inspect", "--help"],
        cwd=bench,
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert "--base" in help_result.stdout


def test_cli_inspect_reports_missing_unstamped_and_stale_artifacts(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing.rl"
    rc = inspect_cli.main(["--base", str(missing), "target"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "missing" in out.lower() or "unavailable" in out.lower()
    assert not missing.exists()

    unstamped = tmp_path / "unstamped.rl"
    publish.publish_view(
        GraphView.empty().apply(
            UpsertNode(("File", "/repo/x.py"), frozenset({"File"}), {"path": "/repo/x.py"})
        ),
        unstamped,
    )
    before = unstamped.read_bytes()
    rc = inspect_cli.main(["--base", str(unstamped), "x"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "unstamped" in out.lower() or "base revision" in out.lower()
    assert unstamped.read_bytes() == before

    target = tmp_path / "base.rl"
    other = tmp_path / "other.rl"
    store = RelateStore()
    store.publish(_stamped_snapshot("rev-a"), SnapshotTarget(target))
    store.publish(_stamped_snapshot("rev-b"), SnapshotTarget(other))
    replacement = other.read_bytes()
    original_reference = RelateStore.reference_for_path

    def racing_reference(
        self: RelateStore, path: Path | str | SnapshotTarget
    ) -> SnapshotRef:
        ref = original_reference(self, path)
        target.write_bytes(replacement)
        return ref

    monkeypatch.setattr(RelateStore, "reference_for_path", racing_reference)
    rc = inspect_cli.main(["--base", str(target), "target"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "stale" in out.lower()
    assert target.read_bytes() == replacement
