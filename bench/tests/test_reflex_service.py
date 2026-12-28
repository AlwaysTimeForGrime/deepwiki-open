"""Query service contracts over the same logical records as the web export."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread

import pytest
import relate

from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.snapshot_reader import SnapshotReader
from cerberus_bench.reflex.app.exploration import cypher
from cerberus_bench.reflex.app.exploration.service import QueryService
from cerberus_bench.reflex.cli import service as service_cli
from cerberus_bench.reflex.cli.service import _QueryHTTPServer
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


def test_post_expansion_and_artifact_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    service = QueryService(_reader(), ARTIFACT)
    artifact = {"artifact": [ARTIFACT]}
    body = {"nodes": [_wire("z.py"), _wire("z.py"), _wire("é.py")], "types": ["CALLS"], "limit": 3}
    assert service.handle("/health", {})[0] == 200
    assert service.handle("/expand", artifact)[0] == 404
    assert service.handle("/cypher", artifact, {"query": "RETURN 1"})[0] == 503
    for route in ("/cypher", "/expand"):
        for query, status in (({}, 400), ({"artifact": ["bad"]}, 400), ({"artifact": ["b" * 64]}, 409)):
            assert service.handle(route, query, body)[0] == status
    assert service.handle("/expand", artifact, body) == (200, {
        "nodeKeys": [_wire("z.py"), _wire("é.py"), _wire("a.py")],
        "edges": [
            {"s": _wire("a.py"), "t": _wire("é.py"), "type": "CALLS"},
            {"s": _wire("z.py"), "t": _wire("a.py"), "type": "CALLS"},
        ],
    })
    for field, value in (("limit", 1), ("limit", True), ("depth", 4), ("types", "CALLS")):
        assert service.handle("/expand", artifact, {**body, field: value})[0] == 400
    assert service.handle("/expand", artifact, {"nodes": [_wire("missing.py")]})[0] == 404
    assert service.handle("/expand", artifact, {**body, "limit": 2})[1]["nodeKeys"] == [
        _wire("z.py"), _wire("é.py"),
    ]
    monkeypatch.setattr("cerberus_bench.reflex.app.exploration.service._EDGE_LIMIT", 1)
    assert len(service.handle("/expand", artifact, body)[1]["edges"]) == 1
    monkeypatch.setattr("cerberus_bench.reflex.app.exploration.service._EDGE_LIMIT", 3)
    assert service.handle("/expand", artifact, {**body, "types": ["CALLS", "OTHER"]})[1]["edges"] == [
        {"s": _wire("a.py"), "t": _wire("é.py"), "type": "CALLS"},
        {"s": _wire("z.py"), "t": _wire("a.py"), "type": "CALLS"},
        {"s": _wire("z.py"), "t": _wire("é.py"), "type": "OTHER"},
    ]


def test_post_framing_over_http() -> None:
    with _QueryHTTPServer(0, QueryService(_reader(), ARTIFACT)) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            for payload, length, expected in (
                (b"{}", "65537", 400), (b"{", "1", 400), (b"[]", "2", 400),
                (b'{"x":1,"x":2}', "13", 400), (b"{}", "-1", 400),
                (b'{"query":"RETURN 1"}', "20", 503),
            ):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.request("POST", f"/cypher?artifact={ARTIFACT}", payload, {"Content-Length": length})
                    response = conn.getresponse()
                    assert response.status == expected, response.read()
                finally:
                    conn.close()
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_native_cypher_query_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = RelateStore()
    ref = store.publish(GraphSnapshot.from_graph(_reader()), SnapshotTarget(tmp_path / "cypher.rl"))
    original = Path(ref.target.path).read_bytes()
    backend = cypher.SnapshotCypher(ref)
    try:
        service = QueryService(store.open(ref), ref.artifact_id, backend)

        def query(statement: str, **options: object) -> tuple[int, dict[str, object]]:
            return service.handle("/cypher", {"artifact": [ref.artifact_id]}, {"query": statement, **options})

        status, body = query("MATCH (n:File) WHERE n.path = $path RETURN n.path AS path, 1 AS value",
                             params={"path": "é.py"})
        assert status == 200 and body == {
            "columns": ["path", "value"], "rows": [["é.py", 1]], "nodeKeys": [], "edgeKeys": [],
            "elapsedMs": body["elapsedMs"], "truncated": False, "truncatedBy": None,
        }
        assert query("RETURN $value AS value", params={"value": {"nested": 1}})[0] == 400
        assert query("RETURN $value AS value", params={"value": float("inf")})[0] == 400
        assert query("RETURN $value AS value", params={"value": [object()]})[0] == 400
        assert query("RETURN $value AS value", params={1: "invalid"})[0] == 400
        assert query("MATCH (n:Absent) RETURN n AS missing")[1]["columns"] == ["missing"]
        assert query("MATCH (n:File) RETURN n ORDER BY n.path", limit=1)[1]["truncatedBy"] == "rows"
        status, path = query("MATCH p=(a:File {path:'z.py'})-[:CALLS]->(b) RETURN p LIMIT 1")
        assert status == 200, path
        assert path["nodeKeys"] == [_wire("a.py"), _wire("z.py")]
        assert path["edgeKeys"] == [{"s": _wire("z.py"), "t": _wire("a.py"), "type": "CALLS"}]
        assert set(path["rows"][0][0]["path"]) == {"nodes", "relationships"}
        for statement in ("CREATE (:File)", "MERGE (:File {path:'new'})", "MATCH (n) SET n.x=1",
                          "/* comment */ MATCH (n) DELETE n"):
            status, error = query(statement)
            assert status == 400 and error["code"] == "readonly"
        assert query("RETURN 'CREATE MERGE SET DELETE' AS text")[1]["rows"] == [["CREATE MERGE SET DELETE"]]
        assert query("MATCH (n) RETURN")[1]["code"] == "syntax"
        # Skip pre-flight entirely and exercise the native connection mode.
        with pytest.raises(relate.OperationalError):
            backend._connection.execute("CREATE (:File {path:'attempt'})")
        assert query("MATCH (n:File) RETURN count(n)")[1]["rows"] == [[4]]

        monkeypatch.setattr(cypher, "_RESPONSE_BYTES", 512)
        status, body = query("MATCH (n:File) RETURN n, $cell AS cell ORDER BY n.path", limit=3,
                             params={"cell": "a" * 1024})
        assert status == 200 and body["truncatedBy"] == "both"
        assert len(cypher.encode_response(body)) <= 512
        assert sorted(row[0]["node"] for row in body["rows"]) == body["nodeKeys"]

        backend._connection.statement_timeout = 0.001
        status, error = query("UNWIND range(1,10000000) AS x RETURN sum(x)")
        assert status == 400 and error["code"] == "timeout"
        assert service.handle("/health", {})[0] == 200
    finally:
        backend.close()
    assert Path(ref.target.path).read_bytes() == original


@pytest.fixture
def native_service(tmp_path: Path):
    store = RelateStore()
    ref = store.publish(GraphSnapshot.from_graph(_reader()), SnapshotTarget(tmp_path / "service.rl"))
    backend = cypher.SnapshotCypher(ref)
    try:
        yield QueryService(store.open(ref), ref.artifact_id, backend), backend, ref.artifact_id
    finally:
        backend.close()


def test_cypher_recursive_projection_and_exact_path_topology(native_service) -> None:
    service, _, artifact = native_service
    params = {"artifact": [artifact]}
    status, body = service.handle("/cypher", params, {
        "query": "MATCH (n:File {path:$path}) RETURN [n.path, {path:n.path}] AS scalars, $list AS values",
        "params": {"path": "a.py", "list": [1, [True, None], "é"]},
    })
    assert status == 200
    assert body["columns"] == ["scalars", "values"]
    assert body["rows"] == [[["a.py", {"path": "a.py"}], [1, [True, None], "é"]]]
    assert body["nodeKeys"] == body["edgeKeys"] == []
    assert body["truncatedBy"] is None
    status, body = service.handle("/cypher", params, {
        "query": "MATCH p=(a:File {path:'z.py'})-[:CALLS*1..2]->(b) RETURN {paths:[p]} AS nested",
    })
    assert status == 200
    assert body["nodeKeys"] == [_wire("a.py"), _wire("z.py"), _wire("é.py")]
    assert body["edgeKeys"] == [
        {"s": _wire("a.py"), "t": _wire("é.py"), "type": "CALLS"},
        {"s": _wire("z.py"), "t": _wire("a.py"), "type": "CALLS"},
    ]
    assert len(body["rows"]) == 4
    assert body["truncatedBy"] is None


@pytest.mark.parametrize("statement", [
    "PROFILE CREATE (:File {path:'bad'})", "EXPLAIN CREATE (:File {path:'bad'})",
    "/* CREATE is not a read */ MATCH (n:File) SET n.path='bad'",
    "MATCH (n:File) REMOVE n.path", "MATCH (n:File) DETACH DELETE n",
])
def test_classified_writes_cannot_mutate_snapshot(native_service, statement: str) -> None:
    service, _, artifact = native_service
    params = {"artifact": [artifact]}
    status, body = service.handle("/cypher", params, {"query": statement})
    assert status == 400 and body["code"] == "readonly"
    assert service.handle("/cypher", params, {
        "query": "MATCH (n:File) RETURN n.path ORDER BY n.path",
    })[1]["rows"] == [["a.py"], ["isolated.py"], ["z.py"], ["é.py"]]


def test_byte_budget_omits_topology_of_replaced_entities(native_service, monkeypatch: pytest.MonkeyPatch) -> None:
    service, _, artifact = native_service
    monkeypatch.setattr(cypher, "_CELL_BYTES", 1)
    status, body = service.handle("/cypher", {"artifact": [artifact]}, {
        "query": "MATCH p=(a:File {path:'z.py'})-[:CALLS]->(b) RETURN p LIMIT 1",
    })
    assert status == 200
    assert body["rows"] == [[{"truncated": True}]]
    assert body["nodeKeys"] == body["edgeKeys"] == []
    assert body["truncated"] is True and body["truncatedBy"] == "bytes"
    assert len(cypher.encode_response(body)) <= cypher._RESPONSE_BYTES


@pytest.mark.parametrize("body", [
    {}, {"query": ""}, {"query": " \n "}, {"query": 1}, {"query": "é" * 8193},
    {"query": "RETURN 1", "limit": 0}, {"query": "RETURN 1", "limit": 2001},
    {"query": "RETURN 1", "limit": True}, {"query": "RETURN 1", "limit": 1.5},
    {"query": "RETURN 1", "params": []}, {"query": "RETURN 1", "params": None},
])
def test_cypher_request_validation(native_service, body: dict[str, object]) -> None:
    service, _, artifact = native_service
    assert service.handle("/cypher", {"artifact": [artifact]}, body)[0] == 400


def test_snapshot_cypher_rejects_changed_artifact(tmp_path: Path) -> None:
    store = RelateStore()
    ref = store.publish(GraphSnapshot.from_graph(_reader()), SnapshotTarget(tmp_path / "changed.rl"))
    path = Path(ref.target.path)
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="snapshot changed"):
        cypher.SnapshotCypher(ref)


def test_http_timeout_then_health_and_successful_query(native_service) -> None:
    service, backend, artifact = native_service
    backend._connection.statement_timeout = 0.001
    with _QueryHTTPServer(0, service) as server:
        server.timeout = 5

        def requests():
            responses = []
            for method, path, payload in (
                ("POST", f"/cypher?artifact={artifact}", json.dumps({
                    "query": "UNWIND range(1,10000000) AS x RETURN sum(x)",
                })),
                ("GET", "/health", None),
                ("POST", f"/cypher?artifact={artifact}", '{"query":"RETURN 1 AS value"}'),
            ):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.request(method, path, payload)
                    response = conn.getresponse()
                    responses.append((response.status, json.loads(response.read())))
                finally:
                    conn.close()
            return responses

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(requests)
            for _ in range(3):
                server.handle_request()
            timeout, health, success = pending.result(timeout=5)
    assert timeout == (400, {"error": "query timed out", "code": "timeout"})
    assert health[0] == 200 and health[1]["artifactId"] == artifact
    assert success[0] == 200 and success[1]["rows"] == [[1]]
    assert success[1]["truncatedBy"] is None


def test_http_host_and_post_framing_guards() -> None:
    with _QueryHTTPServer(0, QueryService(_reader(), ARTIFACT)) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            for headers, payload, expected in (
                ([], b"", 400),
                ([("Content-Length", "2"), ("Content-Length", "2")], b"{}", 400),
                ([("Transfer-Encoding", "chunked"), ("Content-Length", "2")], b"{}", 400),
                ([("Content-Length", "NaN")], b"{}", 400),
                ([("Content-Length", "2"), ("Host", "evil.invalid")], b"{}", 403),
                ([("Content-Length", "24")], b'{"params":{"x":1,"x":2}}', 400),
                ([("Content-Length", "9")], b'{"x":NaN}', 400),
                ([("Content-Length", "1")], b"\xff", 400),
            ):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.putrequest("POST", f"/cypher?artifact={ARTIFACT}", skip_host=True)
                    if not any(name == "Host" for name, _ in headers):
                        conn.putheader("Host", f"localhost:{server.server_port}")
                    for name, value in headers:
                        conn.putheader(name, value)
                    conn.endheaders(payload)
                    response = conn.getresponse()
                    assert response.status == expected, response.read()
                finally:
                    conn.close()
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_expand_global_budget_and_deterministic_sources() -> None:
    service = QueryService(_reader(), ARTIFACT)
    artifact = {"artifact": [ARTIFACT]}
    body = {"nodes": [_wire("z.py"), _wire("isolated.py")], "limit": 3, "depth": 3}
    expected = (200, {
        "nodeKeys": [_wire("isolated.py"), _wire("z.py"), _wire("a.py")],
        "edges": [{"s": _wire("z.py"), "t": _wire("a.py"), "type": "CALLS"}],
    })
    assert service.handle("/expand", artifact, body) == expected
    assert service.handle("/expand", artifact, {**body, "nodes": list(reversed(body["nodes"]))}) == expected
    assert service.handle("/expand", artifact, {**body, "types": []})[1] == {
        "nodeKeys": [_wire("isolated.py"), _wire("z.py")], "edges": [],
    }
    for field, value in (
        ("nodes", []), ("nodes", [_wire("a.py")] * 51), ("nodes", [1]),
        ("depth", 0), ("depth", True), ("limit", 2001), ("types", ["bad name"]),
    ):
        assert service.handle("/expand", artifact, {**body, field: value})[0] == 400


def test_main_shares_one_verified_connection_and_node_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = RelateStore()
    ref = store.publish(GraphSnapshot.from_graph(_reader()), SnapshotTarget(tmp_path / "startup.rl"))
    connect = relate.connect
    connections = []
    queries = []
    paths = []

    class Connection:
        def __init__(self, native):
            self.native = native

        def execute(self, query, *args, **kwargs):
            queries.append(" ".join(query.split()))
            return self.native.execute(query, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self.native, name)

        @property
        def statement_timeout(self):
            return self.native.statement_timeout

        @statement_timeout.setter
        def statement_timeout(self, value):
            self.native.statement_timeout = value

    def counted_connect(path, **kwargs):
        assert kwargs.get("read_only") is True
        assert Path(path).read_bytes() == Path(ref.target.path).read_bytes()
        paths.append(Path(path))
        connection = Connection(connect(path, **kwargs))
        connections.append(connection)
        return connection

    class Server:
        server_port = 0

        def __init__(self, port, service):
            self.service = service

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def serve_forever(self):
            service = self.service
            assert len(connections) == 1
            assert sum(query.startswith("MATCH (n) RETURN elementId(n)") for query in queries) == 1
            assert len(queries) == 3
            assert service._cypher._connection is connections[0]
            assert connections[0].native.statement_timeout == cypher._STATEMENT_TIMEOUT
            assert service.handle("/health", {})[1]["nodes"] == 5
            artifact = {"artifact": [ref.artifact_id]}
            assert service.handle("/search", {**artifact, "q": ["a.py"]})[0] == 200
            assert service.handle("/neighbors", {**artifact, "nodeKey": [_wire("z.py")]})[0] == 200
            assert service.handle("/path", {**artifact, "a": [_wire("z.py")], "b": [_wire("é.py")]})[0] == 200
            assert service.handle("/expand", artifact, {"nodes": [_wire("z.py")]})[0] == 200
            for statement, nodes in (
                ("RETURN 1 AS value", []),
                ("MATCH (n:File {path:'z.py'}) RETURN n", [_wire("z.py")]),
                ("MATCH p=(a:File {path:'z.py'})-[:CALLS]->(b) RETURN p LIMIT 1", [_wire("a.py"), _wire("z.py")]),
            ):
                status, body = service.handle("/cypher", artifact, {"query": statement})
                assert status == 200 and body["nodeKeys"] == nodes
            assert service.handle("/cypher", {"artifact": ["b" * 64]}, {"query": "RETURN 1"})[0] == 409
            raise KeyboardInterrupt

    monkeypatch.setattr(relate, "connect", counted_connect)
    monkeypatch.setattr(service_cli, "_QueryHTTPServer", Server)
    assert service_cli.main(["--snapshot", str(ref.target.path), "--port", "0"]) == 0
    assert len(connections) == 1
    assert not paths[0].parent.exists()
    with pytest.raises(relate.ProgrammingError):
        connections[0].native.execute("RETURN 1")


def test_cypher_engine_fault_returns_500(tmp_path: Path) -> None:
    store = RelateStore()
    ref = store.publish(GraphSnapshot.from_graph(_reader()), SnapshotTarget(tmp_path / "fault.rl"))
    backend = cypher.SnapshotCypher(ref)
    service = QueryService(store.open(ref), ref.artifact_id, backend)
    backend.close()
    assert service.handle("/cypher", {"artifact": [ref.artifact_id]}, {"query": "RETURN 1"}) == (
        500, {"error": "query failed"},
    )


def test_loopback_cors_headers_and_options_preflight() -> None:
    with _QueryHTTPServer(0, QueryService(_reader(), ARTIFACT)) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("OPTIONS", "/cypher", headers={"Origin": "http://127.0.0.1:5199"})
                preflight = conn.getresponse()
                preflight.read()
                assert preflight.status == 204
                assert preflight.getheader("Access-Control-Allow-Origin") == "http://127.0.0.1:5199"
                assert preflight.getheader("Access-Control-Allow-Headers") == "Content-Type"

                conn.request("GET", "/health", headers={"Origin": "http://localhost:5199"})
                health = conn.getresponse()
                health.read()
                assert health.status == 200
                assert health.getheader("Access-Control-Allow-Origin") == "http://localhost:5199"

                conn.request("GET", "/health", headers={"Origin": "https://evil.example"})
                blocked = conn.getresponse()
                blocked.read()
                assert blocked.status == 403
                assert blocked.getheader("Access-Control-Allow-Origin") is None
            finally:
                conn.close()
        finally:
            server.shutdown()
            worker.join(timeout=5)
