from unittest.mock import Mock

import pytest
from neo4j import READ_ACCESS
from neo4j.time import DateTime
from neo4j.vector import Vector

from cerberus_bench.reflex.adapters.neo4j import Neo4jDriver, Neo4jResult, read_snapshot
from cerberus_bench.reflex.adapters.neo4j.snapshot import snapshot_reader
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.model.graph.canonical import normalize_view
from cerberus_bench.reflex.model.graph.revision import GraphRevision
from cerberus_bench.reflex.model.graph.snapshot import SnapshotTarget
from cerberus_bench.reflex.ports.graph.store import UnstampedSnapshotError


def node(identifier, label, **props):
    return {"id": identifier, "labels": [label], "props": props}


def function_node(**props):
    return node("a", "Function", **{
        "name": "a", "path": "example.py", "line_number": 47, "occurrence_index": 0,
        **props,
    })


def call(line, *, end="b"):
    return {"a": "a", "b": end, "kind": "CALLS", "props": {"line_number": line}}


def mock_graph(nodes, edges):
    native = Mock()
    session = native.session.return_value
    tx = session.begin_transaction.return_value

    def run(query, *args):
        if "labels(n)" in query:
            return iter(nodes)
        assert "type(r)" in query
        return iter(edges)

    tx.run.side_effect = run
    return Neo4jDriver(native), native, session, tx


def test_read_snapshot_uses_single_read_tx_and_streams_without_result_cache(monkeypatch):
    def unexpected_cache(*args, **kwargs):
        pytest.fail("snapshot scans must bypass Neo4jResult materialization")

    monkeypatch.setattr(Neo4jResult, "__init__", unexpected_cache)
    driver, native, session, tx = mock_graph(
        [function_node(), node("b", "Function", name="b", path="example.py")], [call(50)]
    )
    snapshot = read_snapshot(driver, database="analytics")
    assert len(snapshot.nodes) == 2
    assert len(snapshot.edges) == 1
    native.session.assert_called_once_with(database="analytics", default_access_mode=READ_ACCESS)
    session.begin_transaction.assert_called_once_with()
    assert tx.run.call_count == 2
    assert "elementId(n)" in tx.run.call_args_list[0].args[0]
    assert "elementId(a)" in tx.run.call_args_list[1].args[0]
    assert "elementId(b)" in tx.run.call_args_list[1].args[0]
    tx.commit.assert_called_once_with()
    session.close.assert_called_once_with()


def test_read_snapshot_multiset_parity_across_scan_orders_and_bool_int_props():
    nodes = [
        function_node(
            isBridge=True, louvain=783, node2vec=[0.25, 0.5],
            graphEmbedding=[0.125, 0.75], reflex_purpose="sample", omitted=None,
        ),
        node("b", "Function", name="b", path="example.py"),
        node("c", "Chunk", path="example.py", chunk_index=0),
    ]
    edges = [call(51), call(52), call(51)]
    first = read_snapshot(mock_graph(nodes, edges)[0])
    second = read_snapshot(mock_graph(nodes[::-1], [edges[1], edges[0], edges[2]])[0])
    key = ("Function", "a", "example.py", 47, 0)
    assert first.nodes[key].props == {
        "name": "a", "path": "example.py", "line_number": 47, "occurrence_index": 0,
        "isBridge": True, "louvain": 783, "node2vec": [0.25, 0.5],
        "graphEmbedding": [0.125, 0.75], "reflex_purpose": "sample",
    }
    assert first.nodes[key].props["isBridge"] is True
    assert len(first.edges) == 3
    assert first.edges != second.edges
    assert normalize_view(first) == normalize_view(second)


def test_read_snapshot_revision_provenance_zero_one_and_multiple_stamps(tmp_path):
    nodes = [function_node(), node("b", "Function", name="b", path="example.py")]
    edges = [call(51), call(51)]
    driver, *_ = mock_graph(nodes, edges)
    unstamped = read_snapshot(driver)
    reader = snapshot_reader(driver)
    key = ("Function", "a", "example.py", 47, 0)
    assert unstamped.base_revision is None and reader.base_revision() is None
    assert reader.nodes() == unstamped.nodes
    assert reader.edges() == unstamped.edges
    assert len(reader.outgoing(key)) == 2
    assert len(reader.subgraph([key]).edges) == 2
    store = RelateStore()
    target = SnapshotTarget(tmp_path / "test.rl")
    with pytest.raises(UnstampedSnapshotError):
        store.publish(unstamped, target)
    nodes.append(node("c", "ReflexRevision", revision="base", root="/sample", source_fingerprint="files"))
    stamped = read_snapshot(driver)
    assert stamped.base_revision == GraphRevision("base", "/sample", "files")
    reopened = store.open(store.publish(stamped, target))
    assert reopened.base_revision() == stamped.base_revision
    assert normalize_view(reopened) == normalize_view(stamped)
    nodes.append(node("d", "ReflexRevision", revision="other"))
    with pytest.raises(ValueError, match="multiple ReflexRevision"):
        read_snapshot(driver)


@pytest.mark.parametrize(("nodes", "edges", "diagnostic"), [
    ([function_node(), {**function_node(), "id": "dup"}], [], "duplicate NodeKey"),
    ([function_node()], [call(1)], "endpoint"),
    ([node("a", "Unknown")], [], "no graph identity"),
    ([function_node(line_number=True)], [], "line_number"),
    ([function_node(occurrence_index=False)], [], "occurrence_index"),
    ([node("c", "Chunk", path="example.py", chunk_index=True)], [], "chunk_index"),
    ([node("r", "ReflexRevision", revision="")], [], "revision"),
    ([node("r", "ReflexRevision", revision=1)], [], "revision"),
    ([node("e", "ReflexEvidence", id="")], [], "id"),
    ([node("e", "ReflexEvidence", id=1)], [], "id"),
    *(
        ([function_node(metric=value)], [], "metric")
        for value in ({}, [1, "bad"], float("nan"), float("inf"), DateTime(2026, 12, 25),
                      Vector([1.0], "f32"))
    ),
])
def test_read_snapshot_diagnostics_for_bad_identities_endpoints_and_properties(
    nodes, edges, diagnostic
):
    driver, _, session, tx = mock_graph(nodes, edges)
    with pytest.raises(ValueError, match=diagnostic):
        read_snapshot(driver)
    tx.rollback.assert_called_once_with()
    session.close.assert_called_once_with()
