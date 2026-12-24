"""Slice 10: graph-native verification stage and single-scratch rebuild."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.reflex import publish, verify as verify_mod
from cerberus_bench.reflex.app.pipeline.runner import (
    SEED_ARTIFACTS,
    run_sequential,
)
from cerberus_bench.reflex.app.pipeline.stages import DeriveVerify
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import Edge, NodeKey
from cerberus_bench.reflex.model.pipeline.stage import StageContext
from support.relate_legacy import connect_legacy_relate

_VERIFY_AVAILABLE = SEED_ARTIFACTS | {
    "imports",
    "chunks",
    "calls",
    "external",
    "external_scip",
    "references",
    "cpg",
}

# Source files under ``root``. Module names are path-derived, so imports must
# name sibling modules exactly (``pkg.util``, ``gamma.helpers``, ...).
FILES = {
    "alpha.py": "import beta\nfrom pkg import util\n",
    "beta.py": "import gamma.helpers\n",
    "gamma/__init__.py": "",
    "gamma/helpers.py": "from . import sibling\nfrom .sibling import thing\nimport alpha\n",
    "gamma/sibling.py": "from .helpers import thing\n",
    "pkg/__init__.py": "from . import util\n",
    "pkg/util.py": "import missing_module\n",
    # Syntax error: imported_modules returns an empty set for it.
    "bad.py": "def broken(:\n",
    # ghost.py deliberately does not exist on disk.
}


def _write_fixture(root: Path) -> None:
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _file(path: str) -> UpsertNode:
    return UpsertNode(("File", path), frozenset({"File"}), {"path": path})


def _fn(name: str, path: str, line: int, **props: object) -> UpsertNode:
    key: NodeKey = ("Function", name, path, line, 0)
    return UpsertNode(
        key,
        frozenset({"Function"}),
        {
            "name": name,
            "path": path,
            "line_number": line,
            "occurrence_index": 0,
            "end_line": line + 3,
            **props,
        },
    )


def _chunk(path: str, index: int, start: int, end: int) -> UpsertNode:
    return UpsertNode(
        ("Chunk", path, index),
        frozenset({"Chunk"}),
        {
            "path": path,
            "chunk_index": index,
            "start_line": start,
            "end_line": end,
        },
    )


def _edge(
    kind: str,
    start: NodeKey,
    end: NodeKey,
    index: int = 0,
    **props: object,
) -> UpsertEdge:
    return UpsertEdge((kind, start, end, index), kind, start, end, props)


def _pre_verify_view(root: Path) -> GraphView:
    """Post-CPG graph exercising all three check families plus typed props."""
    a = (root / "alpha.py").as_posix()
    b = (root / "beta.py").as_posix()
    gh = (root / "gamma" / "helpers.py").as_posix()
    gs = (root / "gamma" / "sibling.py").as_posix()
    sib_init = (root / "pkg" / "__init__.py").as_posix()
    util = (root / "pkg" / "util.py").as_posix()
    bad = (root / "bad.py").as_posix()
    ghost = (root / "ghost.py").as_posix()

    ops: list[UpsertNode | UpsertEdge] = []

    def add(op: UpsertNode | UpsertEdge) -> None:
        ops.append(op)

    for path in (a, b, gh, gs, sib_init, util, bad, ghost):
        add(_file(path))
    add(_file((root / "gamma" / "__init__.py").as_posix()))

    f1: NodeKey = ("Function", "foo", a, 2, 0)
    f2: NodeKey = ("Function", "bar", b, 2, 0)
    f3: NodeKey = ("Function", "helper", gh, 2, 0)
    f4: NodeKey = ("Function", "sib_fn", gs, 2, 0)
    widget: NodeKey = ("Class", "Widget", a, 1, 0)
    extfn: NodeKey = ("ExternalFunction", "ext.util")

    add(_fn("foo", a, 2, end_line=5))
    add(_fn("bar", b, 2, end_line=6))
    add(_fn("helper", gh, 2, end_line=4))
    add(_fn("sib_fn", gs, 2, end_line=5))
    add(
        UpsertNode(
            widget,
            frozenset({"Class"}),
            {
                "name": "Widget",
                "path": a,
                "line_number": 1,
                "occurrence_index": 0,
                "end_line": 5,
            },
        )
    )
    add(
        UpsertNode(
            extfn,
            frozenset({"ExternalFunction"}),
            {"qualified_name": "ext.util", "name": "util"},
        )
    )

    ca: NodeKey = ("Chunk", a, 0)
    cb: NodeKey = ("Chunk", b, 0)
    cc: NodeKey = ("Chunk", gh, 0)
    cd: NodeKey = ("Chunk", gs, 0)
    add(_chunk(a, 0, 1, 10))
    add(_chunk(b, 0, 1, 3))
    add(_chunk(gh, 0, 1, 5))
    add(_chunk(gs, 0, 1, 6))

    fa: NodeKey = ("File", a)
    fb: NodeKey = ("File", b)
    f_gh: NodeKey = ("File", gh)
    f_gs: NodeKey = ("File", gs)
    f_init: NodeKey = ("File", sib_init)
    f_util: NodeKey = ("File", util)
    f_bad: NodeKey = ("File", bad)
    f_ghost: NodeKey = ("File", ghost)

    # IMPORTS: 11 edges, 3 failures (util imports a missing module; ghost is
    # unreadable; bad.py does not parse). The alpha->beta pair is parallel:
    # the second edge omits the required ``source`` prop.
    add(_edge("IMPORTS", fa, fb, 0, source="ast-imports"))
    add(_edge("IMPORTS", fa, fb, 1))
    add(_edge("IMPORTS", fa, f_util, 0, source="ast-imports"))
    add(_edge("IMPORTS", fb, f_gh, 0, source="ast-imports"))
    add(_edge("IMPORTS", f_gh, fa, 0, source="ast-imports"))
    add(_edge("IMPORTS", f_gh, f_gs, 0, source="ast-imports"))
    add(_edge("IMPORTS", f_gs, f_gh, 0, source="ast-imports"))
    add(_edge("IMPORTS", f_init, f_util, 0, source="ast-imports"))
    add(_edge("IMPORTS", f_util, fa, 0, source="ast-imports"))
    add(_edge("IMPORTS", f_ghost, fa, 0, source="ast-imports"))
    add(_edge("IMPORTS", f_bad, fa, 0, source="ast-imports"))

    # CHUNK_OF: 6 edges — full, partial, parallel pair with distinct verdicts,
    # a cross-file bad span, and one edge failing span + typed-prop checks.
    add(_edge("CHUNK_OF", ca, f1, 0, overlap_lines=4))
    add(_edge("CHUNK_OF", ca, f1, 1, overlap_lines=5))
    add(_edge("CHUNK_OF", cb, f2, 0, overlap_lines=2))
    add(_edge("CHUNK_OF", ca, f2, 0, overlap_lines=1))
    add(_edge("CHUNK_OF", cc, f3, 0, overlap_lines="3"))
    add(_edge("CHUNK_OF", cd, f4, 0, overlap_lines=4))

    # CALLS / REFERENCES / external calls: two typed-prop violations.
    add(_edge("CALLS", f1, f2, 0, line_number=3, call_col=5))
    add(_edge("CALLS", f1, f3, 0, line_number=4))
    add(_edge("CALLS", f3, f1, 0, line_number=1, call_col=0))
    add(_edge("CALLS_EXTERNAL", f1, extfn, 0, line_number=2))
    add(_edge("REFERENCES", f1, f3, 0, line_number=7))
    add(_edge("REFERENCES_EXTERNAL", f1, extfn, 0))

    # EVAL_TYPE: one clean, two typed-prop violations.
    add(
        _edge(
            "EVAL_TYPE",
            f1,
            widget,
            0,
            annotation="Widget",
            type_role="return",
        )
    )
    add(
        _edge(
            "EVAL_TYPE",
            f2,
            widget,
            0,
            annotation=123,
            type_role="return",
        )
    )
    add(_edge("EVAL_TYPE", f3, widget, 0, annotation="Widget"))

    # An edge type outside the required-prop table keeps stale stamps.
    add(
        _edge(
            "CONTAINS",
            ("File", a),
            f1,
            0,
            via="ast-cpg",
            reflex_verified=True,
            reflex_method="legacy",
            reflex_iter=1,
        )
    )
    ops.reverse()
    return GraphView.empty().apply(*ops)


def _run_native(view: GraphView, root: Path) -> tuple[GraphView, dict[str, float]]:
    return run_sequential(
        view,
        [DeriveVerify()],
        StageContext(root=root),
        available=_VERIFY_AVAILABLE,
    )


def _run_legacy(view: GraphView, root: Path) -> tuple[int, dict[str, Any], GraphView]:
    with connect_legacy_relate(":memory:") as driver:
        publish.write_view(view, driver)
        with driver.session() as session:
            reference: dict[str, Any] = {
                "imports": verify_mod.check_imports(session, {}, root),
                "chunks": verify_mod.check_chunks(session),
                "typed_totals": verify_mod.count_typed_props(session),
                "typed_bad": verify_mod.check_typed_props(session),
            }
        status = verify_mod.main(
            ["--root", str(root), "--write"], graph_driver=driver
        )
        stamped = publish.read_view(driver)
    return status, reference, stamped


def _edges_of(
    view: GraphView,
    kind: str,
    start: NodeKey | None = None,
    end: NodeKey | None = None,
) -> list[Edge]:
    return [
        e
        for e in view.edges().values()
        if e.type == kind
        and (start is None or e.start == start)
        and (end is None or e.end == end)
    ]


def test_derive_verify_matches_legacy_writer(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_verify_view(root)

    status, reference, legacy_view = _run_legacy(view, root)
    assert status == 1  # bad imports, invalid chunks, typed violations

    result, timings = _run_native(view, root)
    assert "verify" in timings
    report = result.meta["verify"]
    assert isinstance(report, dict)

    # Report parity with the legacy check functions.
    imports_ref = reference["imports"]
    bad_imports_ref = [r for r in imports_ref if not r["ok"]]
    assert report["ok"] is False
    assert report["imports"]["edges"] == len(imports_ref) == 11
    assert report["imports"]["failures"] == len(bad_imports_ref) == 3
    assert {(r["src"], r["dst"]) for r in report["bad_imports"]} == {
        (r["src"], r["dst"]) for r in bad_imports_ref
    }
    chunks_ref = reference["chunks"]
    bad_chunks_ref = [r for r in chunks_ref if not r["ok"]]
    partial_ref = [r for r in chunks_ref if r["ok"] and not r["fully_contains"]]
    assert report["chunks"]["edges"] == len(chunks_ref) == 6
    assert report["chunks"]["invalid"] == len(bad_chunks_ref) == 3
    assert report["chunks"]["partial"] == len(partial_ref) == 1
    assert len(report["bad_chunks"]) == len(bad_chunks_ref)
    typed_totals = reference["typed_totals"]
    assert report["typed_props"]["violations"] == sum(
        typed_totals.values()
    ) == 6
    assert report["typed_props"]["sampled"] == len(
        reference["typed_bad"]
    ) == 6
    assert sorted(
        (v["rel_type"], v["prop"], v["expected"])
        for v in report["typed_violations"]
    ) == sorted(
        (v["rel_type"], v["prop"], v["expected"])
        for v in reference["typed_bad"]
    )

    # Canonical graph parity: stamps, precedence, and untouched edges.
    assert publish.normalize_view(result) == publish.normalize_view(legacy_view)

    a = (root / "alpha.py").as_posix()
    b = (root / "beta.py").as_posix()
    f1 = ("Function", "foo", a, 2, 0)

    # Parallel IMPORTS edges: the one missing ``source`` gets the typed-prop
    # stamp (written last), overriding the ast-import verdict.
    imports = _edges_of(result, "IMPORTS", ("File", a), ("File", b))
    assert len(imports) == 2
    stamped = {e.props.get("source") is not None: e for e in imports}
    assert stamped[True].props["reflex_method"] == "ast-import"
    assert stamped[True].props["reflex_verified"] is True
    assert stamped[True].props["reflex_iter"] == 3
    assert stamped[False].props["reflex_method"] == "typed-prop"
    assert stamped[False].props["reflex_verified"] is False
    assert (
        stamped[False].props["reflex_violation"]
        == "IMPORTS.source expected STRING"
    )

    # Parallel CHUNK_OF edges keep distinct verdicts.
    chunk_edges = _edges_of(result, "CHUNK_OF")
    pair = [
        e for e in chunk_edges if e.start == ("Chunk", a, 0) and e.end == f1
    ]
    assert len(pair) == 2
    verdicts = {
        e.props["overlap_lines"]: e.props["reflex_verified"] for e in pair
    }
    assert verdicts == {4: True, 5: False}
    assert all(e.props["reflex_method"] == "span" for e in pair)

    # The edge failing both span and typed checks ends with the typed-prop
    # stamp and its violation text.
    multi = next(
        e for e in chunk_edges if e.props.get("overlap_lines") == "3"
    )
    assert multi.props["reflex_method"] == "typed-prop"
    assert multi.props["reflex_verified"] is False
    assert (
        multi.props["reflex_violation"]
        == "CHUNK_OF.overlap_lines expected INTEGER"
    )

    # Unchecked edge types keep their pre-existing stamps untouched.
    contains = _edges_of(result, "CONTAINS")
    assert len(contains) == 1
    assert contains[0].props["reflex_method"] == "legacy"
    assert contains[0].props["reflex_iter"] == 1


def test_derive_verify_clean_graph_reports_ok(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    (root / "alpha.py").parent.mkdir(parents=True, exist_ok=True)
    (root / "alpha.py").write_text("import beta\n", encoding="utf-8")
    (root / "beta.py").write_text("", encoding="utf-8")
    a = (root / "alpha.py").as_posix()
    b = (root / "beta.py").as_posix()
    view = GraphView.empty().apply(
        _file(a),
        _file(b),
        _fn("foo", a, 1, end_line=3),
        _chunk(a, 0, 1, 5),
        _edge("IMPORTS", ("File", a), ("File", b), 0, source="ast-imports"),
        _edge(
            "CHUNK_OF",
            ("Chunk", a, 0),
            ("Function", "foo", a, 1, 0),
            0,
            overlap_lines=3,
        ),
    )

    status, _reference, legacy_view = _run_legacy(view, root)
    assert status == 0

    result, _timings = _run_native(view, root)
    report = result.meta["verify"]
    assert isinstance(report, dict)
    assert report["ok"] is True
    assert report["imports"] == {"edges": 1, "failures": 0}
    assert report["chunks"] == {"edges": 1, "invalid": 0, "partial": 0}
    assert report["typed_props"] == {"violations": 0, "sampled": 0}
    assert publish.normalize_view(result) == publish.normalize_view(legacy_view)


def test_typed_prop_violation_cap_samples_100(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    a = (root / "alpha.py").as_posix()
    f1: NodeKey = ("Function", "foo", a, 1, 0)
    f2: NodeKey = ("Function", "bar", a, 5, 0)
    ops: list[UpsertNode | UpsertEdge] = [
        _fn("foo", a, 1),
        _fn("bar", a, 5),
    ]
    # 105 parallel CALLS edges missing ``call_col``: 105 violations, cap 100.
    for index in range(105):
        ops.append(
            _edge("CALLS", f1, f2, index, line_number=index + 1)
        )
    view = GraphView.empty().apply(*ops)

    result, _timings = _run_native(view, root)
    report = result.meta["verify"]
    assert isinstance(report, dict)
    assert report["ok"] is False
    assert report["typed_props"] == {"violations": 105, "sampled": 100}
    assert len(report["typed_violations"]) == 100
    assert all(
        v["rel_type"] == "CALLS" and v["prop"] == "call_col"
        for v in report["typed_violations"]
    )

    stamped = [
        e
        for e in result.edges().values()
        if e.type == "CALLS"
        and e.props.get("reflex_method") == "typed-prop"
    ]
    assert len(stamped) == 100
    assert all(
        e.props["reflex_violation"] == "CALLS.call_col expected INTEGER"
        for e in stamped
    )


def test_derive_verify_rerun_is_idempotent(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_verify_view(root)

    first, _ = _run_native(view, root)
    second, _ = _run_native(first, root)
    assert publish.normalize_view(second) == publish.normalize_view(first)


def test_derive_verify_failure_surfaces_as_stage_result_not_exception(
    tmp_path: Path,
) -> None:
    """A bad graph returns a failing report with stamps, never raises."""
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_verify_view(root)

    result, _timings = _run_native(view, root)
    report = result.meta["verify"]
    assert isinstance(report, dict)
    assert report["ok"] is False
    # Stamps are still emitted, matching ``verify --write`` parity.
    assert any(
        e.props.get("reflex_method") == "ast-import"
        for e in result.edges().values()
    )


def test_derive_verify_missing_file_path_fails_before_ops(
    tmp_path: Path,
) -> None:
    """A File endpoint without ``path`` crashes like legacy ``Path(None)``."""
    root = (tmp_path / "proj").resolve()
    src: NodeKey = ("File", "x")
    dst: NodeKey = ("File", "y")
    view = GraphView.empty().apply(
        UpsertNode(src, frozenset({"File"}), {}),
        UpsertNode(dst, frozenset({"File"}), {}),
        _edge("IMPORTS", src, dst, 0, source="ast-imports"),
    )
    with pytest.raises(TypeError):
        _run_native(view, root)
