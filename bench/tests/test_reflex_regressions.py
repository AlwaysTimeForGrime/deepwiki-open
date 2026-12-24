"""Regression tests for reflex writer correctness fixes.

Each test pins a defect found by audit: byte-vs-char column math on
non-ASCII identifiers, double-counted chunk coverage for nested
definitions, arity verdicts that ``inspect.signature`` would reject, and
SCIP index validation that must reject empty or foreign-root indexes.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.reflex.adapters.relate.store import RelateStore
from support.relate_legacy import RelateLegacyDriver

from cerberus_bench.reflex.arityaudit import classify
from cerberus_bench.reflex.chunks import score_coverage, union_lines
from cerberus_bench.reflex.positions import callee_token_pos
from cerberus_bench.reflex.scipgen import validate_index
from cerberus_bench.reflex.adapters.scip.pb2 import scip_pb2
from support.scip import decode_wire


def _call_pos(source: str) -> tuple[int, int]:
    tree = ast.parse(source)
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call))
    pos = callee_token_pos(call.func)
    assert pos is not None
    return pos


def test_callee_token_pos_multibyte_attribute() -> None:
    # `obj.méthode()`: the attribute token starts at byte column 8
    # (x = obj. is 8 bytes); `len("méthode")` is 7 chars but 8 UTF-8 bytes,
    # so char-length subtraction lands one column too far right.
    line, col = _call_pos("x = obj.méthode()\n")
    assert (line, col) == (1, 8)


def test_callee_token_pos_ascii_unchanged() -> None:
    line, col = _call_pos("x = obj.method()\n")
    assert (line, col) == (1, 8)


def test_callee_token_pos_bare_name() -> None:
    line, col = _call_pos("result = func(1)\n")
    assert (line, col) == (1, 9)


def test_union_lines_overlapping_and_disjoint() -> None:
    assert union_lines([(1, 5), (3, 8), (20, 22)]) == 11
    assert union_lines([]) == 0
    assert union_lines([(5, 2)]) == 0


def test_score_coverage_nested_definitions_count_once() -> None:
    # Chunk covers lines 1-30. Outer function spans 1-20 with a nested def at
    # 10-15 (counted once via union, twice via per-edge sum), a third function
    # covers 22-28, and lines 21, 29-30 are uncovered. Union = 20 + 7 = 27.
    chunks = [{"path": "p.py", "index": 0, "start": 1, "end": 30}]
    edges = [
        {"path": "p.py", "index": 0, "fl": 1, "fe": 20},
        {"path": "p.py", "index": 0, "fl": 10, "fe": 15},
        {"path": "p.py", "index": 0, "fl": 22, "fe": 28},
    ]
    (row,) = score_coverage(chunks, edges)
    assert row["function_lines"] == 27
    assert row["purity"] == pytest.approx(27 / 30)


def test_score_coverage_chunk_without_functions() -> None:
    chunks = [{"path": "p.py", "index": 0, "start": 1, "end": 10}]
    (row,) = score_coverage(chunks, [])
    assert row["function_lines"] == 0
    assert row["purity"] == 0.0


def _row(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "star_args": False,
        "posonly": 0,
        "r_arity": None,
        "arity": 1,
        "r_n_defaults": None,
        "n_defaults": 0,
        "r_vararg": None,
        "vararg": False,
        "r_varkw": None,
        "varkw": False,
        "r_params": None,
        "params": ["a"],
        "r_kwonly": None,
        "kwonly": [],
        "r_kwonly_required": None,
        "kwonly_required": [],
        "kw_names": [],
        "arg_count": 1,
        "sig_spec": None,
        "r_sig_spec": None,
    }
    base.update(overrides)
    return base


def _spec(*entries: tuple[str, str, bool]) -> str:
    import json

    return json.dumps(
        [{"name": n, "kind": k, "default": d} for n, k, d in entries]
    )


def test_bind_missing_required_kwonly_flagged() -> None:
    # def f(a, *, key): ... called as f(1) — key is required.
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False), ("key", "kwonly", False))
    )
    assert classify(row) == "KEYWORD"


def test_bind_optional_kwonly_not_flagged() -> None:
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False), ("key", "kwonly", True))
    )
    assert classify(row) == "OK"


def test_bind_duplicate_binding_with_varkw() -> None:
    # def f(a, **kw): ... called as f(1, a=2) — `a` is bound twice; **kwargs
    # does not absorb the duplicate.
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False), ("kw", "var_kw", False)),
        kw_names=["a"],
        arg_count=1,
    )
    assert classify(row) == "MULTI_VALUE"


def test_bind_unknown_kw_with_varkw_ok() -> None:
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False), ("kw", "var_kw", False)),
        kw_names=["extra"],
        arg_count=1,
    )
    assert classify(row) == "OK"


def test_bind_posonly_now_verifiable() -> None:
    # def f(a, /, b): ... called as f(1, b=2) binds fine — posonly no longer
    # forces UNVERIFIABLE when a sig_spec is present.
    row = _row(
        sig_spec=_spec(
            ("a", "posonly", False), ("b", "pos_or_kw", False)
        ),
        kw_names=["b"],
        arg_count=1,
    )
    assert classify(row) == "OK"
    # ...and f(1, 2, a=3) names a positional-only param by keyword — a
    # keyword error, not UNVERIFIABLE. (f(1, a=2) is POSITIONAL: 'b' is
    # genuinely missing.)
    row2 = _row(
        sig_spec=_spec(
            ("a", "posonly", False), ("b", "pos_or_kw", False)
        ),
        kw_names=["a"],
        arg_count=2,
    )
    assert classify(row2) == "KEYWORD"


def test_bind_too_many_positional() -> None:
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False)), arg_count=3
    )
    assert classify(row) == "POSITIONAL"


def test_bind_missing_positional() -> None:
    row = _row(
        sig_spec=_spec(
            ("a", "pos_or_kw", False), ("b", "pos_or_kw", False)
        ),
        arg_count=1,
    )
    assert classify(row) == "POSITIONAL"


def test_validate_index_rejects_empty(tmp_path: Path) -> None:
    out = tmp_path / "empty.scip"
    out.write_bytes(b"")
    with pytest.raises(SystemExit):
        validate_index(out, tmp_path, 1)


def test_validate_index_rejects_zero_documents(tmp_path: Path) -> None:
    out = tmp_path / "empty.scip"
    out.write_bytes(scip_pb2.Index().SerializeToString())
    with pytest.raises(SystemExit):
        validate_index(out, tmp_path, 0)


def test_validate_index_rejects_wrong_root(tmp_path: Path) -> None:
    index = scip_pb2.Index()
    index.metadata.project_root = "file:///C:/somewhere/else/"
    index.documents.add(relative_path="x.py")
    out = tmp_path / "foreign.scip"
    out.write_bytes(index.SerializeToString())
    with pytest.raises(SystemExit):
        validate_index(out, tmp_path, 0)


def test_call_sites_skip_tokenless_callable() -> None:
    # `handlers[0]()` calls whatever the subscript yields; the position of
    # `handlers` is a reference to the variable, not a call target. Registering
    # it as a site makes references.py drop the REFERENCES row while calls.py
    # proposes a CALLS row the Function-only write query cannot store.
    from cerberus_bench.reflex.calls import call_sites

    src = "def f():\n    handlers = [helper]\n    handlers[0]()\n    return handlers[0]\n"
    sites = call_sites(ast.parse(src))
    # Line 3 is the only ast.Call; its func is a Subscript with no name token.
    assert not any(line == 3 for line, _ in sites)
    # Control: a plain name call still registers its site.
    src2 = "def f():\n    helper()\n"
    assert (2, 4) in call_sites(ast.parse(src2))


def test_enclosing_owner_body_only_and_lambda_shadow() -> None:
    # Defaults/annotations evaluate in the enclosing scope; a lambda body is
    # not the enclosing function's call and has no node of its own.
    from cerberus_bench.reflex.calls import enclosing
    from cerberus_bench.reflex.positions import LineNumber, ScipCol

    src = (
        "def helper():\n"          # 1
        "    pass\n"               # 2
        "\n"                       # 3
        "def outer():\n"           # 4
        "    def inner(value=helper()):\n"  # 5 — default evaluates in outer
        "        return helper()\n"        # 6 — inner's body
        "    return lambda: helper()\n"    # 7 — lambda body: unresolved
        "\n"                       # 8
        "def top(x=helper()):\n"   # 9 — module-level default: unresolved
        "    pass\n"               # 10
    )
    lines = str(src).splitlines()
    owner = enclosing(ast.parse(src), lines, 0)  # 0 = UTF-8/ASCII units

    assert owner(LineNumber(5), ScipCol(20)) == ("outer", 4)  # inner's default
    assert owner(LineNumber(6), ScipCol(15)) == ("inner", 5)  # inner's body
    assert owner(LineNumber(7), ScipCol(19)) is None  # lambda body
    assert owner(LineNumber(9), ScipCol(10)) is None  # module-level default
    # Ordinary call in outer's own body still attributes to outer.
    assert owner(LineNumber(7), ScipCol(4)) == ("outer", 4)


@pytest.fixture
def relate_db() -> Any:
    """Embedded Relate instance — the same engine the live graph runs on."""
    relate = pytest.importorskip("relate")
    db = relate.connect(":memory:")
    yield db
    db.close()


@pytest.mark.parametrize("failed_method", ["textDocument/prepareCallHierarchy", "callHierarchy/outgoingCalls"])
def test_lsp_failure_replays_and_preserves_existing_edges(
    tmp_path: Path, failed_method: str
) -> None:
    from cerberus_bench.reflex import external, pilot
    from cerberus_bench.reflex.lsp_script import RecordingLsp, ScriptedLsp
    from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
    from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
    from cerberus_bench.reflex.model.graph.records import EdgeKey, NodeKey

    root = tmp_path.resolve()
    source = root / "probe.py"
    source.write_text("def probe():\n    return None\n", encoding="utf-8")
    path = source.as_posix()
    caller: NodeKey = ("Function", path, 1, "probe", 0)
    target: NodeKey = ("ExternalFunction", "external.probe")
    edge: EdgeKey = ("CALLS_EXTERNAL", caller, target, 2)
    view = GraphView.empty().apply(
        UpsertNode(caller, frozenset({"Function"}), {"path": path, "name": "probe", "line_number": 1}),
        UpsertNode(target, frozenset({"ExternalFunction"}), {"qualified_name": "external.probe"}),
        UpsertEdge(edge, "CALLS_EXTERNAL", caller, target, {"source": external.LSP_CALL_SOURCE}),
    )

    class FailingLsp:
        def request(self, method: str, params: dict[str, object] | None) -> object:
            if method == failed_method:
                raise RuntimeError("test lookup failed")
            return [{"name": "probe"}] if method == "textDocument/prepareCallHierarchy" else None

        def notify(self, method: str, params: dict[str, object] | None) -> None:
            pass

        def close(self) -> None:
            pass

    recording = RecordingLsp(FailingLsp())

    def _recording_lsp() -> RecordingLsp:
        return recording

    def _scripted_lsp() -> ScriptedLsp:
        return ScriptedLsp(script)

    live = pilot.stage_external(view, pilot.Ctx(root=root, lsp_factory=_recording_lsp))
    assert edge in live.edges()
    external_meta = live.meta["external"]
    assert isinstance(external_meta, dict)
    assert external_meta["failed"] == 1
    script = root / "lsp.json"
    script.write_text(json.dumps(recording.script()), encoding="utf-8")
    replay, _ = pilot.run_batch(
        view, ["external"], pilot.Ctx(root=root, lsp_factory=_scripted_lsp)
    )
    assert replay.edges() == live.edges()
    assert replay.meta == live.meta


def test_scip_consistency_distinguishes_external_refs_from_conflicting_identity(
    tmp_path: Path,
) -> None:
    from cerberus_bench.reflex.indexcheck import (
        InconsistentIndexError,
        require_consistent,
    )

    root = tmp_path / "project"
    index = scip_pb2.Index()
    index.metadata.project_root = root.as_uri()
    doc = index.documents.add(relative_path="example.py")
    doc.occurrences.add(symbol="scip-python python project 1 example/f().", symbol_roles=1)
    for name in ("max", "min", "sum"):
        doc.occurrences.add(symbol=f"scip-python python python-stdlib 3.14 builtins/{name}().")
    require_consistent(decode_wire(index.SerializeToString()), "external-only.scip")

    doc.occurrences.add(symbol="scip-python python wrong . `project.example`/f().")
    with pytest.raises(InconsistentIndexError, match="conflicting project identities"):
        require_consistent(decode_wire(index.SerializeToString()), "wrong-project.scip")


def test_reference_resolves_only_the_named_symbol_on_a_shared_line(
    tmp_path: Path,
) -> None:
    from cerberus_bench.reflex import references
    from cerberus_bench.reflex.publish import write_view
    from support.relate_legacy import connect_legacy_relate
    from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
    from cerberus_bench.reflex.app.pipeline.seed import seed_view

    source = tmp_path / "probe.py"
    source.write_text("a = 1; b = 2\ndef use():\n    return a\n", encoding="utf-8")
    index = scip_pb2.Index()
    doc = index.documents.add(relative_path=source.name)
    for name, span, role in (
        ("a.", [0, 0, 1], 1), ("b.", [0, 7, 8], 1),
        ("use().", [1, 4, 7], 1), ("a.", [2, 11, 12], 0),
    ):
        doc.occurrences.add(symbol=f"scip-python python . . probe/{name}", range=span, symbol_roles=role)
    scip = tmp_path / "index.scip"
    scip.write_bytes(index.SerializeToString())
    with connect_legacy_relate(":memory:") as db:
        write_view(seed_view(decode_wire(index.SerializeToString()), tmp_path), db)
        assert references.main(["--root", str(tmp_path), "--scip", str(scip), "--write"], graph_driver=db) == 0
        rows = db.execute("MATCH (a)-[:REFERENCES]->(b) RETURN a.name AS src, b.name AS dst")
        assert [(row["src"], row["dst"]) for row in rows] == [("use", "a")]


def test_chunk_verifier_checks_file_and_recorded_overlap() -> None:
    from support.relate_legacy import connect_legacy_relate
    from cerberus_bench.reflex.verify import check_chunks

    with connect_legacy_relate(":memory:") as db, db.session() as session:
        session.run("""
            CREATE (c:Chunk {path: 'a.py', start_line: 1, end_line: 3}),
                   (f:Function {path: 'a.py', line_number: 1, end_line: 2}),
                   (g:Function {path: 'b.py', line_number: 1, end_line: 2}),
                   (c)-[:CHUNK_OF {overlap_lines: 2}]->(f),
                   (c)-[:CHUNK_OF {overlap_lines: 99}]->(f),
                   (c)-[:CHUNK_OF {overlap_lines: 2}]->(g)
        """).consume()
        rows = check_chunks(session)
        assert sorted((row["ok"], row["fully_contains"]) for row in rows) == [
            (False, False), (False, False), (True, True),
        ]


def test_relate_execute_write_rolls_back_if_callback_fails() -> None:
    from support.relate_legacy import connect_legacy_relate

    def refresh(tx: Any) -> None:
        tx.run("MATCH (n:Probe) DELETE n").consume()
        tx.run("CREATE (:Probe {name: 'replacement'})").consume()
        raise ValueError("refresh failed")

    with connect_legacy_relate(":memory:") as db, db.session() as session:
        session.run("CREATE (:Probe {name: 'original'})").consume()
        with pytest.raises(ValueError, match="refresh failed"):
            session.execute_write(refresh)
        assert [row["name"] for row in session.run("MATCH (n:Probe) RETURN n.name AS name")] == ["original"]


def test_build_rejects_snapshot_as_measurement_destination(tmp_path: Path) -> None:
    from cerberus_bench.reflex.pipeline import main

    target = tmp_path / "base.rl"
    target.write_bytes(b"existing snapshot")
    with pytest.raises(SystemExit) as error:
        main(["--root", str(tmp_path), "--target", str(target), "--measure", str(target)])
    assert error.value.code == 2
    assert target.read_bytes() == b"existing snapshot"


def test_signature_worker_ignores_module_stdout_and_keeps_static_parameters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench.reflex.adapters.runtime import worker_resolve

    (tmp_path / "signature_probe_fixture.py").write_text(
        "print('module is ready')\n"
        "class Target:\n"
        "    @staticmethod\n"
        "    def static(text): pass\n"
        "    def instance(self, text): pass\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    prefix = "signature_probe_fixture.Target."
    rows = worker_resolve(sys.executable, [prefix + "static", prefix + "instance"])
    for name in ("static", "instance"):
        assert rows[prefix + name]["runtime_params"] == ["text"]
        assert rows[prefix + name]["runtime_arity"] == 1


def test_failed_trace_does_not_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench.reflex import trace

    def forbid_write(*args: object) -> None:
        pytest.fail("failed trace reached the writer")

    def _empty_capture(*_args: object) -> tuple[list[dict[str, object]], int]:
        return ([], 2)

    monkeypatch.setattr(sys, "argv", ["trace", "--root", str(tmp_path), "--write"])
    monkeypatch.setattr(trace, "capture", _empty_capture)
    monkeypatch.setattr(trace, "_write_edges", forbid_write)
    assert trace.main() == 2


def test_datapi_marks_sparse_node_and_relationship_properties_nullable() -> None:
    from cerberus_bench.reflex.datapi import read_graph

    class CountResult:
        def single(self) -> dict[str, int]:
            return {"t": 2}

    class Session:
        def run(self, query: str, **params: object) -> Any:
            if "DISTINCT label" in query:
                return [{"label": "Function"}]
            if "count(n) AS t" in query:
                return CountResult()
            if "keys(n)" in query:
                return [
                    {"k": "name", "types": ["STRING NOT NULL"], "present": 2},
                    {"k": "docstring", "types": ["STRING NOT NULL"], "present": 1},
                ]
            if "keys(r)" in query:
                return [{"rel": "CALLS", "k": "source", "types": ["STRING NOT NULL"], "present": 1}]
            return [{"rel": "CALLS", "from_label": "Function", "to_label": "Function", "n": 2}]

    nodes, _, relationships, *_ = read_graph(Session())
    assert nodes["Function"] == {"name": ("String", True), "docstring": ("String", False)}
    assert relationships["CALLS"]["source"] == ("String", False)


def test_graphrag_rejects_index_on_a_different_vector_property(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("neo4j_graphrag")
    from cerberus_bench.reflex import graphrag

    class Driver:
        def execute_query(self, query: str, **kwargs: object) -> tuple[list[dict[str, object]], None, None]:
            assert query.startswith("SHOW VECTOR INDEXES")
            assert kwargs["index"] == "chunk_embeddings"
            return [{"labelsOrTypes": ["Chunk"], "properties": ["embedding"]}], None, None

        def close(self) -> None:
            pass

    questions = tmp_path / "questions.json"
    questions.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["graphrag", "--questions", str(questions), "--embedder", "pplx"])
    for key in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD"):
        monkeypatch.setenv(key, "test")

    def _driver(*_args: object, **_kwargs: object) -> Driver:
        return Driver()

    monkeypatch.setattr(graphrag.GraphDatabase, "driver", _driver)
    with pytest.raises(SystemExit, match=r"must index Chunk\.pplx_embedding"):
        graphrag.main()


_CALL_SITE: dict[str, object] = {
    "path": "C:/x/f.py",
    "line": 10,
    "caller_name": "f",
    "detail": "mod.fn",
    "call_line": 55,
    "call_col": 8,
}


def _edge_sources(db: RelateLegacyDriver) -> list[str]:
    return sorted(
        str(r["src"])
        for r in db.execute(
            "MATCH ()-[r:CALLS_EXTERNAL]->() RETURN r.source AS src"
        )
    )


@pytest.mark.parametrize("first", ["scip", "lsp"])
def test_calls_external_provenance_survives_both_write_orders(
    relate_db: Any, first: str
) -> None:
    """SCIP and LSP observe the same call site; each keeps its own edge.

    Both writers MERGE on caller/call position *and* source, so writing in
    either order yields two edges — and deleting one source's edges leaves
    the other's observation intact.
    """
    from cerberus_bench.reflex import external, external_scip

    relate_db.execute(
        "CREATE (f:Function {name:'f', path:'C:/x/f.py', line_number:10})"
    )
    relate_db.execute(
        "CREATE (e:ExternalFunction {qualified_name:'mod.fn'})"
    )
    merges = [
        ("scip", external_scip.EDGE_MERGE),
        ("lsp", external.LSP_CALL_MERGE),
    ]
    def _first_key(item: tuple[str, str]) -> bool:
        return item[0] != first

    merges.sort(key=_first_key)
    for _, query in merges:
        relate_db.execute(query, {"rows": [_CALL_SITE]})

    assert _edge_sources(relate_db) == [
        "pyrefly-lsp-call-hierarchy",
        "pyrefly-scip-external",
    ]

    # Removing the LSP observation leaves the SCIP edge.
    relate_db.execute(
        "MATCH ()-[r:CALLS_EXTERNAL]->() "
        "WHERE r.source = 'pyrefly-lsp-call-hierarchy' DELETE r"
    )
    assert _edge_sources(relate_db) == ["pyrefly-scip-external"]

    # Restore LSP, then removing the SCIP observation leaves the LSP edge.
    relate_db.execute(external.LSP_CALL_MERGE, {"rows": [_CALL_SITE]})
    relate_db.execute(
        "MATCH ()-[r:CALLS_EXTERNAL]->() "
        "WHERE r.source = 'pyrefly-scip-external' DELETE r"
    )
    assert _edge_sources(relate_db) == ["pyrefly-lsp-call-hierarchy"]
