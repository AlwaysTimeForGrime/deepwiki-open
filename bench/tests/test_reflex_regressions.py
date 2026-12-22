"""Regression tests for reflex writer correctness fixes.

Each test pins a defect found by audit: byte-vs-char column math on
non-ASCII identifiers, double-counted chunk coverage for nested
definitions, arity verdicts that ``inspect.signature`` would reject, and
SCIP index validation that must reject empty or foreign-root indexes.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from cerberus_bench.reflex.arityaudit import classify
from cerberus_bench.reflex.chunks import score_coverage, union_lines
from cerberus_bench.reflex.positions import callee_token_pos
from cerberus_bench.reflex.scipgen import validate_index
from cerberus_bench.reflex import scip_pb2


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


def _row(**overrides) -> dict:
    base = {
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
    assert classify(row) == "KEYWORD"  # pyrefly: ignore[bad-argument-type]


def test_bind_optional_kwonly_not_flagged() -> None:
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False), ("key", "kwonly", True))
    )
    assert classify(row) == "OK"  # pyrefly: ignore[bad-argument-type]


def test_bind_duplicate_binding_with_varkw() -> None:
    # def f(a, **kw): ... called as f(1, a=2) — `a` is bound twice; **kwargs
    # does not absorb the duplicate.
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False), ("kw", "var_kw", False)),
        kw_names=["a"],
        arg_count=1,
    )
    assert classify(row) == "MULTI_VALUE"  # pyrefly: ignore[bad-argument-type]


def test_bind_unknown_kw_with_varkw_ok() -> None:
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False), ("kw", "var_kw", False)),
        kw_names=["extra"],
        arg_count=1,
    )
    assert classify(row) == "OK"  # pyrefly: ignore[bad-argument-type]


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
    assert classify(row) == "OK"  # pyrefly: ignore[bad-argument-type]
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
    assert classify(row2) == "KEYWORD"  # pyrefly: ignore[bad-argument-type]


def test_bind_too_many_positional() -> None:
    row = _row(
        sig_spec=_spec(("a", "pos_or_kw", False)), arg_count=3
    )
    assert classify(row) == "POSITIONAL"  # pyrefly: ignore[bad-argument-type]


def test_bind_missing_positional() -> None:
    row = _row(
        sig_spec=_spec(
            ("a", "pos_or_kw", False), ("b", "pos_or_kw", False)
        ),
        arg_count=1,
    )
    assert classify(row) == "POSITIONAL"  # pyrefly: ignore[bad-argument-type]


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
    lines = src.splitlines()
    owner = enclosing(ast.parse(src), lines, 0)  # 0 = UTF-8/ASCII units

    assert owner(5, 20) == ("outer", 4)    # inner's default -> outer
    assert owner(6, 15) == ("inner", 5)    # inner's body -> inner
    assert owner(7, 19) is None            # lambda body -> unresolved
    assert owner(9, 10) is None            # module-level default -> unresolved
    # Ordinary call in outer's own body still attributes to outer.
    assert owner(7, 4) == ("outer", 4)     # `return` line belongs to outer


@pytest.fixture
def relate_db():
    """Embedded Relate instance — the same engine the live graph runs on."""
    relate = pytest.importorskip("relate")
    db = relate.connect(":memory:")
    yield db
    db.close()


_CALL_SITE = {
    "path": "C:/x/f.py",
    "line": 10,
    "caller_name": "f",
    "detail": "mod.fn",
    "call_line": 55,
    "call_col": 8,
}


def _edge_sources(db) -> list[str]:
    return sorted(
        r["src"]
        for r in db.execute(
            "MATCH ()-[r:CALLS_EXTERNAL]->() RETURN r.source AS src"
        )
    )


@pytest.mark.parametrize("first", ["scip", "lsp"])
def test_calls_external_provenance_survives_both_write_orders(
    relate_db, first: str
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
    merges.sort(key=lambda m: m[0] != first)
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
