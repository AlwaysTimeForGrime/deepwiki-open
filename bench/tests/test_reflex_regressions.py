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

from cerberus_bench.reflex.adapters.scip.decode import validate_index
from cerberus_bench.reflex.app.evidence.signatures import classify
from cerberus_bench.reflex.helpers.chunks import (
    ChunkEdgeRow,
    ChunkSpanRow,
    score_coverage,
    union_lines,
)
from cerberus_bench.reflex.helpers.positions import callee_token_pos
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
    chunks: list[ChunkSpanRow] = [
        {"path": "p.py", "index": 0, "start": 1, "end": 30}
    ]
    edges: list[ChunkEdgeRow] = [
        {"path": "p.py", "index": 0, "fl": 1, "fe": 20},
        {"path": "p.py", "index": 0, "fl": 10, "fe": 15},
        {"path": "p.py", "index": 0, "fl": 22, "fe": 28},
    ]
    (row,) = score_coverage(chunks, edges)
    assert row["function_lines"] == 27
    assert row["purity"] == pytest.approx(27 / 30)


def test_score_coverage_chunk_without_functions() -> None:
    chunks: list[ChunkSpanRow] = [
        {"path": "p.py", "index": 0, "start": 1, "end": 10}
    ]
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
    from cerberus_bench.reflex.helpers.calls import call_sites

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
    from cerberus_bench.reflex.helpers.calls import enclosing
    from cerberus_bench.reflex.helpers.positions import LineNumber, ScipCol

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
    from cerberus_bench.reflex.helpers import external
    from cerberus_bench.reflex.app.pipeline import runner as app_runner
    from cerberus_bench.reflex.app.pipeline.stages import ResolveExternalCalls
    from cerberus_bench.reflex.adapters.lsp import RecordingLsp, ScriptedLsp
    from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
    from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
    from cerberus_bench.reflex.model.graph.records import EdgeKey, NodeKey
    from cerberus_bench.reflex.model.pipeline.stage import StageContext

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

    live, _ = app_runner.run_sequential(
        view,
        [ResolveExternalCalls(lsp_factory=_recording_lsp)],
        StageContext(root=root),
    )
    assert edge in live.edges()
    external_meta = live.meta["external"]
    assert isinstance(external_meta, dict)
    assert external_meta["failed"] == 1
    script = root / "lsp.json"
    script.write_text(json.dumps(recording.script()), encoding="utf-8")
    replay, _ = app_runner.run_parallel(
        view,
        [ResolveExternalCalls(lsp_factory=_scripted_lsp)],
        StageContext(root=root),
    )
    assert replay.edges() == live.edges()
    assert replay.meta == live.meta


def test_scip_consistency_distinguishes_external_refs_from_conflicting_identity(
    tmp_path: Path,
) -> None:
    from cerberus_bench.reflex.helpers.indexcheck import (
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
    from cerberus_bench.reflex.app.pipeline.runner import SEED_ARTIFACTS, run_sequential
    from cerberus_bench.reflex.app.pipeline.seed import seed_view
    from cerberus_bench.reflex.app.pipeline.stages import DeriveReferences
    from cerberus_bench.reflex.model.pipeline.stage import StageContext

    source = tmp_path / "probe.py"
    source.write_text("a = 1; b = 2\ndef use():\n    return a\n", encoding="utf-8")
    index = scip_pb2.Index()
    index.metadata.project_root = tmp_path.as_uri()
    doc = index.documents.add(relative_path=source.name)
    for name, span, role in (
        ("a.", [0, 0, 1], 1), ("b.", [0, 7, 8], 1),
        ("use().", [1, 4, 7], 1), ("a.", [2, 11, 12], 0),
    ):
        doc.occurrences.add(symbol=f"scip-python python . . probe/{name}", range=span, symbol_roles=role)
    decoded = decode_wire(index.SerializeToString())
    seeded = seed_view(decoded, tmp_path)
    derived, _ = run_sequential(
        seeded,
        [DeriveReferences()],
        StageContext(root=tmp_path, scip=decoded),
        available=SEED_ARTIFACTS | {"external", "external_scip", "stubresolve"},
    )
    refs = [e for e in derived.edges().values() if e.type == "REFERENCES"]
    assert [(derived.nodes()[e.start].props["name"], derived.nodes()[e.end].props["name"]) for e in refs] == [("use", "a")]


def test_chunk_verifier_checks_file_and_recorded_overlap() -> None:
    from cerberus_bench.reflex.app.pipeline.runner import SEED_ARTIFACTS, run_sequential
    from cerberus_bench.reflex.app.pipeline.stages import DeriveVerify
    from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
    from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
    from cerberus_bench.reflex.model.graph.records import NodeKey
    from cerberus_bench.reflex.model.pipeline.stage import StageContext

    chunk_key: NodeKey = ("Chunk", "a.py", 0)
    f_ok: NodeKey = ("Function", "f", "a.py", 1, 0)
    f_other: NodeKey = ("Function", "g", "b.py", 1, 0)
    view = GraphView.empty().apply(
        UpsertNode(chunk_key, frozenset({"Chunk"}), {"path": "a.py", "chunk_index": 0, "start_line": 1, "end_line": 3}),
        UpsertNode(f_ok, frozenset({"Function"}), {"name": "f", "path": "a.py", "line_number": 1, "end_line": 2}),
        UpsertNode(f_other, frozenset({"Function"}), {"name": "g", "path": "b.py", "line_number": 1, "end_line": 2}),
        UpsertEdge(("CHUNK_OF", chunk_key, f_ok, 0), "CHUNK_OF", chunk_key, f_ok, {"overlap_lines": 2}),
        UpsertEdge(("CHUNK_OF", chunk_key, f_ok, 1), "CHUNK_OF", chunk_key, f_ok, {"overlap_lines": 99}),
        UpsertEdge(("CHUNK_OF", chunk_key, f_other, 0), "CHUNK_OF", chunk_key, f_other, {"overlap_lines": 2}),
    )
    verified, _ = run_sequential(
        view,
        [DeriveVerify()],
        StageContext(root=Path(".")),
        available=SEED_ARTIFACTS | {"imports", "chunks", "calls", "external", "external_scip", "references", "cpg"},
    )
    report = verified.meta["verify"]
    assert isinstance(report, dict)
    assert report["chunks"] == {"edges": 3, "invalid": 2, "partial": 0}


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


@pytest.mark.parametrize("scip_first", [True, False])
def test_calls_external_provenance_survives_both_write_orders(
    tmp_path: Path, scip_first: bool
) -> None:
    """SCIP and LSP observe the same call site; each keeps its own edge."""
    from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
    from cerberus_bench.reflex.app.pipeline.runner import SEED_ARTIFACTS, run_sequential
    from cerberus_bench.reflex.app.pipeline.seed import seed_view
    from cerberus_bench.reflex.app.pipeline.stages import (
        DeriveExternalScip,
        ResolveExternalCalls,
    )
    from cerberus_bench.reflex.model.pipeline.stage import StageContext

    root = tmp_path.resolve()
    source = root / "f.py"
    source.write_text("import mod\ndef f():\n    return mod.fn()\n", encoding="utf-8")
    index = scip_pb2.Index()
    index.metadata.project_root = root.as_uri()
    doc = index.documents.add(relative_path="f.py", language="python")
    doc.occurrences.add(symbol="scip-python python . . f/f().", symbol_roles=1, range=[1, 4, 5])
    doc.occurrences.add(symbol="scip-python python mod 1.0 mod/fn().", symbol_roles=0, range=[2, 15, 17])
    decoded = decode_wire(index.SerializeToString())
    script = root / "lsp.json"
    script.write_text(
        json.dumps(
            {
                "functions": {
                    f"{source}:2": {
                        "prepare": [{"name": "f"}],
                        "calls": {
                            "f": [
                                {
                                    "to": {"name": "fn", "detail": "mod.fn", "uri": "file:///site/mod.py"},
                                    "fromRanges": [{"start": {"line": 2, "character": 15}}],
                                }
                            ]
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    lsp_stage = ResolveExternalCalls(lsp_factory=lambda: ScriptedLsp(script))
    scip_stage = DeriveExternalScip()
    stages = [scip_stage, lsp_stage] if scip_first else [lsp_stage, scip_stage]
    out, _ = run_sequential(
        seed_view(decoded, root),
        stages,
        StageContext(root=root, scip=decoded),
        available=SEED_ARTIFACTS,
    )
    sources = sorted(str(e.props["source"]) for e in out.edges().values() if e.type == "CALLS_EXTERNAL")
    assert sources == ["pyrefly-lsp-call-hierarchy", "pyrefly-scip-external"]
