"""Slice 13: exact snapshot endpoint identities in the Relate writer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.adapters.relate.snapshot import (
    read_snapshot,
    write_snapshot,
)
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, Node, NodeKey
from cerberus_bench.reflex.model.graph.revision import revision_from_nodes
from cerberus_bench.reflex.model.graph.snapshot import (
    GraphSnapshot,
    SnapshotTarget,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader


def _fn(
    name: str, path: str, line: int, occ: int | None, **props: object
) -> tuple[NodeKey, Node]:
    p: dict[str, object] = {
        "name": name,
        "path": path,
        "line_number": line,
        **props,
    }
    if occ is not None:
        p["occurrence_index"] = occ
    key: NodeKey = ("Function", name, path, line, occ if occ is not None else 0)
    return key, Node(frozenset({"Function"}), p)


def _roundtrip(snapshot: GraphSnapshot) -> GraphSnapshot:
    with RelateDriver.connect(":memory:") as driver:
        write_snapshot(snapshot, driver)
        return read_snapshot(driver)


def _edge_facts(
    graph: GraphSnapshot | GraphView | GraphReader,
) -> list[tuple[str, NodeKey, NodeKey, tuple[tuple[str, object], ...]]]:
    edges = graph.edges if isinstance(graph, GraphSnapshot) else graph.edges()
    return sorted(
        (e.type, e.start, e.end, tuple(sorted(e.props.items())))
        for e in edges.values()
    )


def _snapshot(nodes: dict[NodeKey, Node], edges: dict[EdgeKey, Edge]) -> GraphSnapshot:
    return GraphSnapshot(
        nodes=nodes, edges=edges, base_revision=revision_from_nodes(nodes)
    )


def _stamped_snapshot(
    nodes: dict[NodeKey, Node], edges: dict[EdgeKey, Edge]
) -> GraphSnapshot:
    """A snapshot carrying a ReflexRevision node so store.publish accepts it."""
    from cerberus_bench.reflex.model.graph.revision import GraphRevision

    rev_key: NodeKey = ("ReflexRevision", "r1")
    rev_node = Node(
        frozenset({"ReflexRevision"}),
        {
            "revision": "r1",
            "root": "/p",
            "source_fingerprint": "fp",
            "runtime_status": "pending",
        },
    )
    nodes = {**nodes, rev_key: rev_node}
    snapshot = GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=GraphRevision(
            revision="r1", root="/p", source_fingerprint="fp"
        ),
    )
    return snapshot


def test_omitted_occurrence_index_resolves_exact_endpoint() -> None:
    """A node without ``occurrence_index`` must not fan out to its sibling."""
    caller_k, caller = _fn("caller", "/p/a.py", 1, 0)
    plain_k, plain = _fn("dup", "/p/b.py", 2, None)
    occ_k, occ = _fn("dup", "/p/b.py", 2, 1)
    edge = Edge("REFERENCES", caller_k, plain_k, {"line_number": 3})
    snapshot = _snapshot(
        {caller_k: caller, plain_k: plain, occ_k: occ},
        {("REFERENCES", 0): edge},
    )
    out = _roundtrip(snapshot)
    assert _edge_facts(out) == _edge_facts(snapshot)
    # The writer-local join prop never survives publication.
    for node in out.nodes.values():
        assert "__snapshot_ref__" not in node.props


def test_empty_external_qualified_name_resolves_exact_endpoint() -> None:
    """An ExternalFunction with ``qualified_name=""`` uses its name key."""
    caller_k, caller = _fn("caller", "/p/a.py", 1, 0)
    ext_k: NodeKey = ("ExternalFunction", "name", "ext")
    ext = Node(
        frozenset({"ExternalFunction"}),
        {"name": "ext", "qualified_name": ""},
    )
    edge = Edge("REFERENCES_EXTERNAL", caller_k, ext_k, {"line_number": 4})
    snapshot = _snapshot(
        {caller_k: caller, ext_k: ext},
        {("REFERENCES_EXTERNAL", 0): edge},
    )
    out = _roundtrip(snapshot)
    assert _edge_facts(out) == _edge_facts(snapshot)
    assert out.nodes[ext_k].props["qualified_name"] == ""


def test_offsetting_double_and_missing_matches_cannot_pass() -> None:
    """One double match plus one missing match must not equal the batch size."""
    caller_k, caller = _fn("caller", "/p/a.py", 1, 0)
    plain_k, plain = _fn("dup", "/p/b.py", 2, None)
    occ_k, occ = _fn("dup", "/p/b.py", 2, 1)
    ext_k: NodeKey = ("ExternalFunction", "name", "ext")
    ext = Node(
        frozenset({"ExternalFunction"}),
        {"name": "ext", "qualified_name": ""},
    )
    # Two REFERENCES_EXTERNAL rows in one batch: the first would have
    # double-matched under prop identity, the second matched nothing —
    # written == len(batch) coincidentally under the old aggregate check.
    e1 = Edge("REFERENCES_EXTERNAL", caller_k, plain_k, {"line_number": 3})
    e2 = Edge("REFERENCES_EXTERNAL", caller_k, ext_k, {"line_number": 4})
    snapshot = _snapshot(
        {caller_k: caller, plain_k: plain, occ_k: occ, ext_k: ext},
        {("REFERENCES_EXTERNAL", 0): e1, ("REFERENCES_EXTERNAL", 1): e2},
    )
    out = _roundtrip(snapshot)
    assert _edge_facts(out) == _edge_facts(snapshot)
    # Parallel edges to the same endpoints keep distinct identities.
    e3 = Edge("CALLS", caller_k, plain_k, {"line_number": 9, "call_col": 1})
    e4 = Edge("CALLS", caller_k, plain_k, {"line_number": 9, "call_col": 2})
    parallel = _snapshot(
        {caller_k: caller, plain_k: plain},
        {("CALLS", 0): e3, ("CALLS", 1): e4},
    )
    out2 = _roundtrip(parallel)
    assert _edge_facts(out2) == _edge_facts(parallel)


def test_missing_endpoint_fails_before_replace(tmp_path: Path) -> None:
    store = RelateStore()
    caller_k, caller = _fn("caller", "/p/a.py", 1, 0)
    good_edge = Edge("CALLS", caller_k, caller_k, {"line_number": 1})
    good = _stamped_snapshot({caller_k: caller}, {("CALLS", 0): good_edge})
    target = tmp_path / "base.rl"
    ref = store.publish(good, SnapshotTarget(target))
    reader = store.open(ref)
    assert reader.base_revision() == good.base_revision

    dangling: NodeKey = ("Function", "ghost", "/p/a.py", 9, 0)
    bad = _stamped_snapshot(
        {caller_k: caller},
        {("CALLS", 0): Edge("CALLS", caller_k, dangling, {})},
    )
    with pytest.raises(ValueError, match="missing node"):
        store.publish(bad, SnapshotTarget(target))
    # The previous artifact is still the published one and stays readable.
    again = store.open(store.reference_for_path(target))
    assert _edge_facts(again) == _edge_facts(good)


def test_input_snapshot_ref_prop_survives_roundtrip() -> None:
    """A node already carrying ``__snapshot_ref__`` must not lose it."""
    key: NodeKey = ("Function", "caller", "/p/a.py", 1, 0)
    node = Node(
        frozenset({"Function"}),
        {
            "name": "caller",
            "path": "/p/a.py",
            "line_number": 1,
            "occurrence_index": 0,
            "__snapshot_ref__": "user-owned-value",
        },
    )
    edge = Edge("CALLS", key, key, {"line_number": 1})
    snapshot = _snapshot({key: node}, {("CALLS", 0): edge})
    out = _roundtrip(snapshot)
    assert out.nodes[key].props["__snapshot_ref__"] == "user-owned-value"
    assert _edge_facts(out) == _edge_facts(snapshot)


def test_unstamped_snapshot_rejected_before_writing(tmp_path: Path) -> None:
    from cerberus_bench.reflex.model.graph.snapshot import GraphSlice
    from cerberus_bench.reflex.ports.graph.store import UnstampedSnapshotError

    caller_k, caller = _fn("caller", "/p/a.py", 1, 0)
    unstamped = GraphSnapshot.from_slice(
        GraphSlice(nodes={caller_k: caller}, edges={}), base_revision=None
    )
    with pytest.raises(UnstampedSnapshotError):
        RelateStore().publish(unstamped, SnapshotTarget(tmp_path / "x.rl"))
    assert not (tmp_path / "x.rl").exists()
