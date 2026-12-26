"""Query service contracts over the same logical records as the web export."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.snapshot_reader import SnapshotReader
from cerberus_bench.reflex.app.exploration.service import QueryService
from cerberus_bench.reflex.model.graph.layout import canonical_layout_json, layout_input_fingerprint
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, Node, NodeKey
from cerberus_bench.reflex.model.graph.revision import GraphRevision
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot, SnapshotTarget

ARTIFACT = "a" * 64


def _key(name: str) -> NodeKey:
    return ("File", name)


def _wire(name: str) -> str:
    return canonical_layout_json(_key(name))


def _reader(*, stale: bool = False, stamped: bool = True) -> SnapshotReader:
    revision = GraphRevision("rev", "", "") if stamped else None
    stamp_key = ("ReflexRevision", "rev")
    nodes: dict[NodeKey, Node] = {
        _key(name): Node(frozenset({"File"}), {
            "path": name, "viz_x": float(index), "viz_y": 0.0,
        })
        for index, name in enumerate(("z.py", "a.py", "é.py", "isolated.py"))
    }
    nodes[stamp_key] = Node(frozenset({"ReflexRevision"}), {
        "revision": "rev", "viz_x": 0.0, "viz_y": 1.0,
    })
    edges: dict[EdgeKey, Edge] = {
        (kind, _key(start), _key(end), index): Edge(kind, _key(start), _key(end), {})
        for index, (kind, start, end) in enumerate([
            ("CALLS", "z.py", "a.py"), ("CALLS", "z.py", "a.py"),
            ("CALLS", "a.py", "é.py"), ("OTHER", "z.py", "é.py"),
        ])
    }
    graph = GraphSnapshot(nodes, edges, revision)
    metadata = {"schema_version": 1, "input_fingerprint": layout_input_fingerprint(graph)}
    stamp = nodes[stamp_key]
    nodes[stamp_key] = Node(stamp.labels, {**stamp.props, "viz_layout": canonical_layout_json(metadata)})
    if stale:
        node = nodes[_key("z.py")]
        nodes[_key("z.py")] = Node(node.labels, {**node.props, "purpose": "changed"})
    return SnapshotReader(graph)


def test_snapshot_queries_use_logical_keys_and_preserve_parallel_edges() -> None:
    service = QueryService(_reader(), ARTIFACT)
    status, body = service.handle("/health", {})
    assert status == 200 and body["artifactId"] == ARTIFACT and body["nodes"] == 5

    def query(path: str, **params: str) -> dict[str, object]:
        status, body = service.handle(path, {"artifact": [ARTIFACT], **{
            key: [value] for key, value in params.items()
        }})
        assert status == 200, body
        return body

    assert query("/node", nodeKey=_wire("é.py"))["viz_x"] == 2.0
    hits = query("/search", q="Z.PY")["results"]
    assert isinstance(hits, list) and [hit["nodeKey"] for hit in hits] == [_wire("z.py")]
    ego = query("/neighbors", nodeKey=_wire("z.py"), types="CALLS", depth="2")
    assert isinstance(ego["nodes"], list) and [node["nodeKey"] for node in ego["nodes"]] == [
        _wire("z.py"), _wire("a.py"), _wire("é.py"),
    ]
    assert ego["edges"] == [
        {"s": _wire("a.py"), "t": _wire("é.py"), "type": "CALLS"},
        {"s": _wire("z.py"), "t": _wire("a.py"), "type": "CALLS"},
        {"s": _wire("z.py"), "t": _wire("a.py"), "type": "CALLS"},
    ]
    assert query("/path", a=_wire("z.py"), b=_wire("é.py"), types="CALLS")["path"] == [
        _wire("z.py"), _wire("a.py"), _wire("é.py"),
    ]


def test_validation_and_artifact_mismatch_after_service_swap() -> None:
    reader = _reader()
    service = QueryService(reader, ARTIFACT)
    other = QueryService(reader, "b" * 64)
    for route in ("/node", "/search", "/neighbors", "/path"):
        assert service.handle(route, {})[0] == 400
        assert other.handle(route, {"artifact": [ARTIFACT]})[0] == 409
    for path, params, status in (
        ("/node", {"nodeKey": ["42"]}, 400),
        ("/node", {"nodeKey": [_wire("absent.py")]}, 404),
        ("/neighbors", {"nodeKey": [_wire("absent.py")]}, 404),
        ("/neighbors", {"nodeKey": [_wire("z.py")], "depth": ["4"]}, 400),
        ("/neighbors", {"nodeKey": [_wire("z.py")], "limit": ["-1"]}, 400),
        ("/search", {"q": ["x"], "limit": ["NaN"]}, 400),
        ("/path", {"a": [_wire("z.py")], "b": [_wire("é.py")], "maxDepth": ["99"]}, 400),
        ("/path", {"a": [_wire("z.py")], "b": [_wire("isolated.py")]}, 404),
    ):
        assert service.handle(path, {"artifact": [ARTIFACT], **params})[0] == status
    with pytest.raises(ValueError, match="stamped"):
        QueryService(_reader(stamped=False), ARTIFACT)
    with pytest.raises(ValueError, match="stale layout"):
        QueryService(_reader(stale=True), ARTIFACT)


def test_real_export_identity_and_artifact_swap(tmp_path: Path) -> None:
    web = Path(__file__).resolve().parents[2] / "reflex-web"
    script = web / "scripts/export_graph.py"
    if not script.is_file():
        pytest.skip("reflex-web checkout absent")
    reader = _reader()
    store = RelateStore()
    ref = store.publish(GraphSnapshot.from_graph(reader), SnapshotTarget(tmp_path / "first.rl"))
    graph_json = tmp_path / "graph.json"
    result = subprocess.run(
        [sys.executable, "-B", str(script), "--snapshot", str(ref.target.path),
         "--out", str(graph_json)], cwd=web,
        capture_output=True, text=True, check=False, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(graph_json.read_text(encoding="utf-8"))
    assert payload["meta"]["artifactId"] == ref.artifact_id
    assert [node["key"] for node in payload["nodes"]] == list(map(str, range(5)))
    by_key = {node["nodeKey"]: node for node in payload["nodes"]}
    assert by_key[_wire("z.py")]["key"] != "0"

    first = QueryService(store.open(ref), ref.artifact_id)
    search = {"artifact": [ref.artifact_id], "q": ["z.py"]}
    status, response = first.handle("/search", search)
    assert status == 200 and isinstance(response["results"], list)
    assert by_key[response["results"][0]["nodeKey"]]["path"] == "z.py"

    nodes = dict(reader.nodes())
    original = nodes[_key("z.py")]
    nodes[_key("z.py")] = Node(original.labels, {**original.props, "viz_x": 10.0})
    other = GraphSnapshot(nodes, reader.edges(), reader.base_revision())
    next_ref = store.publish(other, SnapshotTarget(tmp_path / "second.rl"))
    swapped = store.open(next_ref)
    assert swapped.base_revision() == reader.base_revision()
    assert next_ref.artifact_id != ref.artifact_id
    restarted = QueryService(swapped, next_ref.artifact_id)
    assert restarted.handle("/search", search)[0] == 409
