"""Slice 12: graph-native references stage and scratch-free rebuild."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from cerberus_bench.reflex import pipeline, publish, references as references_mod
from cerberus_bench.reflex.app.pipeline.runner import SEED_ARTIFACTS, run_sequential
from cerberus_bench.reflex.app.pipeline.stages import DeriveReferences
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import Op, UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import Edge, NodeKey
from cerberus_bench.reflex.model.pipeline.stage import StageContext
from cerberus_bench.reflex.model.scip.index import (
    UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
)
from support.relate_legacy import connect_legacy_relate

_AVAILABLE = SEED_ARTIFACTS | {"external", "external_scip", "stubresolve"}

P = "scip-python python alpha 0.0 alpha/"
PB = "scip-python python beta 0.0 beta/"
FAKE = "scip-python python fakepkg 1.0 fakepkg/"

ALPHA_SRC = """\
VALUE = 10

def target():
    return VALUE

class Base:
    pass

class Derived(Base):
    pass

def caller():
    x = target
    y = target()
    z: target = None
    note = "héllo"; y2 = target()
    v = VALUE
    return x

ALIAS = target
"""

BETA_SRC = """\
def dup():
    pass

def nowhere():
    pass

if FLAG:
    def ambig():
        pass
else:
    def ambig():
        pass

def nominal():
    return dup

def beta_caller():
    a = dup
    b = ambig
    c = nowhere
    d = nominal
    e = ext_fn
    f = widget
    g = mystery
    h = badlang
    i = dup
    return a
"""

DUP_A = f"{PB}dup()."
DUP_B = f"{PB}Holder#dup()."
AMBIG = f"{PB}ambig()."
NOWHERE = f"{PB}nowhere()."
NOMINAL = f"{PB}nominal()."
EXT_FN = f"{FAKE}ext_fn()."
WIDGET = f"{FAKE}Widget#"
MYSTERY = "scip-python python __unknown__ 0.0 __unknown__/mystery()."
BADLANG = "rust crate 1.0 foo/badlang()."


def _index(root: Path) -> ScipIndex:
    alpha_occurrences = (
        # Definitions (symbol_roles bit 0).
        ScipOccurrence(symbol=f"{P}VALUE.", symbol_roles=1, range=(0, 0, 5)),
        ScipOccurrence(symbol=f"{P}target().", symbol_roles=1, range=(2, 4, 10)),
        ScipOccurrence(symbol=f"{P}Base#", symbol_roles=1, range=(5, 6, 10)),
        ScipOccurrence(symbol=f"{P}Derived#", symbol_roles=1, range=(8, 6, 13)),
        ScipOccurrence(symbol=f"{P}caller().", symbol_roles=1, range=(11, 4, 10)),
        # VALUE read inside ``target`` — non-call reference.
        ScipOccurrence(symbol=f"{P}VALUE.", symbol_roles=0, range=(3, 11, 16)),
        # ``Base`` in ``class Derived(Base)`` — class level, no owner.
        ScipOccurrence(symbol=f"{P}Base#", symbol_roles=0, range=(8, 14, 18)),
        # ``target`` reads inside ``caller``.
        ScipOccurrence(symbol=f"{P}target().", symbol_roles=0, range=(12, 8, 14)),
        # ``target()`` call site — CALLS owns it, never a REFERENCES edge.
        ScipOccurrence(symbol=f"{P}target().", symbol_roles=0, range=(13, 8, 14)),
        ScipOccurrence(symbol=f"{P}target().", symbol_roles=0, range=(14, 7, 13)),
        # ``target()`` after a non-ASCII char: char col 25, byte col 26.
        ScipOccurrence(symbol=f"{P}target().", symbol_roles=0, range=(15, 25, 31)),
        ScipOccurrence(symbol=f"{P}VALUE.", symbol_roles=0, range=(16, 8, 13)),
        # ``ALIAS = target`` — module level, no owner.
        ScipOccurrence(symbol=f"{P}target().", symbol_roles=0, range=(18, 8, 14)),
    )
    beta_occurrences = (
        ScipOccurrence(symbol=DUP_A, symbol_roles=1, range=(0, 4, 7)),
        ScipOccurrence(symbol=DUP_B, symbol_roles=1, range=(0, 4, 7)),
        ScipOccurrence(symbol=NOWHERE, symbol_roles=1, range=(3, 4, 11)),
        ScipOccurrence(symbol=AMBIG, symbol_roles=1, range=(7, 8, 13)),
        ScipOccurrence(symbol=AMBIG, symbol_roles=1, range=(10, 8, 13)),
        ScipOccurrence(symbol=NOMINAL, symbol_roles=1, range=(13, 4, 11)),
        # ``return dup`` inside ``nominal`` — caller has no graph node.
        ScipOccurrence(symbol=DUP_A, symbol_roles=0, range=(14, 11, 14)),
        ScipOccurrence(symbol=DUP_A, symbol_roles=0, range=(17, 8, 11)),
        ScipOccurrence(symbol=AMBIG, symbol_roles=0, range=(18, 8, 13)),
        ScipOccurrence(symbol=NOWHERE, symbol_roles=0, range=(19, 8, 15)),
        ScipOccurrence(symbol=NOMINAL, symbol_roles=0, range=(20, 8, 15)),
        ScipOccurrence(symbol=EXT_FN, symbol_roles=0, range=(21, 8, 14)),
        ScipOccurrence(symbol=WIDGET, symbol_roles=0, range=(22, 8, 14)),
        ScipOccurrence(symbol=MYSTERY, symbol_roles=0, range=(23, 8, 15)),
        ScipOccurrence(symbol=BADLANG, symbol_roles=0, range=(24, 8, 15)),
        ScipOccurrence(symbol=DUP_B, symbol_roles=0, range=(25, 8, 11)),
    )
    return ScipIndex(
        metadata=ScipMetadata(project_root=root.as_uri()),
        documents=(
            ScipDocument(
                relative_path="alpha.py",
                language="python",
                position_encoding=UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
                occurrences=alpha_occurrences,
                symbols=(),
            ),
            ScipDocument(
                relative_path="beta.py",
                language="python",
                position_encoding=UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
                occurrences=beta_occurrences,
                symbols=(),
            ),
        ),
    )


def _fixture(tmp_path: Path) -> tuple[Path, ScipIndex]:
    root = (tmp_path / "proj").resolve()
    root.mkdir(parents=True)
    (root / "alpha.py").write_text(ALPHA_SRC, encoding="utf-8")
    (root / "beta.py").write_text(BETA_SRC, encoding="utf-8")
    return root, _index(root)


def _fn(name: str, path: str, line: int, occ: int = 0, **props: object) -> UpsertNode:
    return UpsertNode(
        ("Function", name, path, line, occ),
        frozenset({"Function"}),
        {
            "name": name,
            "path": path,
            "line_number": line,
            "occurrence_index": occ,
            **props,
        },
    )


def _node(key: NodeKey, label: str, **props: object) -> UpsertNode:
    return UpsertNode(key, frozenset({label}), dict(props))


def _edge(kind: str, start: NodeKey, end: NodeKey, key: str, **props: object) -> UpsertEdge:
    return UpsertEdge((kind, key), kind, start, end, props)


def _pre_stage_view(root: Path, peer_path: Path, *, reverse: bool = False) -> GraphView:
    """Post-stubresolve graph: callers, duplicate defs, externals, stale edges."""
    apath = (root / "alpha.py").as_posix()
    bpath = (root / "beta.py").as_posix()
    ppath = peer_path.as_posix()

    target = ("Function", "target", apath, 3, 0)
    value = ("Variable", "VALUE", apath, 1, 0)
    caller = ("Function", "caller", apath, 12, 0)
    caller_dup = ("Function", "caller", apath, 12, 1)
    dup0 = ("Function", "dup", bpath, 1, 0)
    dup1 = ("Function", "dup", bpath, 1, 1)
    beta_caller = ("Function", "beta_caller", bpath, 17, 0)
    ext_fn = ("ExternalFunction", "fakepkg.ext_fn")
    widget = ("ExternalClass", "Widget")
    peer_fn = ("Function", "peer_fn", ppath, 5, 0)

    ops: list[Op] = [
        _fn("target", apath, 3),
        _node(value, "Variable", name="VALUE", path=apath,
              line_number=1, occurrence_index=0),
        _fn("caller", apath, 12),
        _fn("caller", apath, 12, occ=1),
        _fn("dup", bpath, 1),
        _fn("dup", bpath, 1, occ=1),
        _fn("beta_caller", bpath, 17),
        _fn("peer_fn", ppath, 5),
        _node(ext_fn, "ExternalFunction", name="ext_fn", module="fakepkg",
              qualified_name="fakepkg.ext_fn"),
        _node(widget, "ExternalClass", name="Widget", module="fakepkg",
              qualified_name="fakepkg.Widget"),
        # ``nominal`` and ``nowhere`` intentionally have no nodes: their
        # reference rows must produce no edges (missing endpoints).
        # Stale REFERENCES edges under the root — deleted, then recreated
        # fresh where a current row matches (extra props are lost).
        _edge("REFERENCES", caller, target, "stale-pos",
              line_number=99, call_col=1, confidence_label="EXTRACTED",
              resolution_tier=1, source="pyrefly-scip+ast", extra="lost"),
        _edge("REFERENCES", caller, target, "stale-real",
              line_number=13, call_col=8, confidence_label="EXTRACTED",
              resolution_tier=1, source="pyrefly-scip+ast", extra="lost"),
        _edge("REFERENCES", caller_dup, value, "stale-real-dup",
              line_number=17, call_col=8, confidence_label="EXTRACTED",
              resolution_tier=1, source="pyrefly-scip+ast"),
        # Stale external edges: one recreated, one dropped.
        _edge("REFERENCES_EXTERNAL", beta_caller, ext_fn, "stale-ext",
              line_number=22, call_col=8, source="pyrefly-scip-external",
              extra="lost"),
        _edge("REFERENCES_EXTERNAL", beta_caller, widget, "stale-ext-drop",
              line_number=99, call_col=1, source="pyrefly-scip-external"),
        # A CALLS edge must survive the REFERENCES-family deletes.
        _edge("CALLS", caller, target, "calls-keep",
              line_number=14, call_col=8, source="pyrefly-scip+ast"),
        # Peer-root caller: outside the delete scope entirely.
        _edge("REFERENCES", peer_fn, target, "peer-keep",
              line_number=1, call_col=0, confidence_label="EXTRACTED",
              resolution_tier=1, source="pyrefly-scip+ast", extra="kept"),
    ]
    if reverse:
        ops.reverse()
    return GraphView.empty().apply(*ops)


def _run_native(view: GraphView, root: Path, index: ScipIndex):
    return run_sequential(
        view,
        [DeriveReferences()],
        StageContext(root=root, scip=index),
        available=_AVAILABLE,
    )


def _run_legacy(view: GraphView, root: Path, index: ScipIndex):
    with connect_legacy_relate(":memory:") as driver:
        publish.write_view(view, driver)
        status = references_mod.main(
            ["--root", str(root), "--write"],
            graph_driver=driver,
            scip_index=index,
        )
        assert status == 0
        return publish.read_view(driver)


def _edges_of(view: GraphView, kind: str) -> list[Edge]:
    return [e for e in view.edges().values() if e.type == kind]


def test_references_stage_matches_legacy_writer(tmp_path: Path) -> None:
    root, index = _fixture(tmp_path)
    peer_path = (tmp_path / "peer.py").resolve()
    view = _pre_stage_view(root, peer_path)

    legacy_view = _run_legacy(view, root, index)
    result, timings = _run_native(view, root, index)

    assert "references" in timings
    assert publish.normalize_view(result) == publish.normalize_view(legacy_view)

    meta = cast(dict[str, object], result.meta["references"])
    # 9 internal rows (4 alpha + 5 beta), 2 external rows; nowhere/nominal
    # rows and the nominal-caller row match no endpoints.
    assert meta["internal_rows"] == 9
    assert meta["external_rows"] == 2
    assert meta["written"] == 9
    assert meta["external_written"] == 2
    assert meta["skipped_unknown"] == 1
    assert meta["skipped_external"] == 1
    assert meta["skipped_ambiguous"] == 1

    apath = (root / "alpha.py").as_posix()
    bpath = (root / "beta.py").as_posix()
    target = ("Function", "target", apath, 3, 0)
    value = ("Variable", "VALUE", apath, 1, 0)
    caller = ("Function", "caller", apath, 12, 0)
    caller_dup = ("Function", "caller", apath, 12, 1)
    dup0 = ("Function", "dup", bpath, 1, 0)
    dup1 = ("Function", "dup", bpath, 1, 1)
    beta_caller = ("Function", "beta_caller", bpath, 17, 0)

    refs = _edges_of(result, "REFERENCES")
    ext_refs = _edges_of(result, "REFERENCES_EXTERNAL")
    # Caller fan-out: every alpha caller row lands on both occurrence
    # duplicates; the unicode call sites produced no edges. Plus the one
    # preserved peer-root edge.
    assert len(refs) == 10
    assert len(ext_refs) == 2
    pairs = {(e.start, e.end) for e in refs}
    assert (target, value) in pairs
    assert (caller, target) in pairs and (caller_dup, target) in pairs
    assert (caller, value) in pairs and (caller_dup, value) in pairs
    assert (beta_caller, dup0) in pairs and (beta_caller, dup1) in pairs
    assert not any(e.start == beta_caller and e.end == dup1 and
                   e.props.get("line_number") != 26 for e in refs)
    # Call sites never become REFERENCES edges.
    assert not any(
        e.props.get("line_number") in (14, 16) for e in refs
    )
    # Stamps and merge props.
    for edge in refs:
        assert edge.props["confidence_label"] == "EXTRACTED"
        assert edge.props["resolution_tier"] == 1
        assert edge.props["source"] == "pyrefly-scip+ast"
    for edge in ext_refs:
        assert set(edge.props) == {"line_number", "call_col", "source"}
        assert edge.props["source"] == "pyrefly-scip-external"
    # Peer-root edge preserved with its extra prop; stale edges gone.
    peer_edges = [
        e for e in refs
        if e.start == ("Function", "peer_fn", peer_path.as_posix(), 5, 0)
    ]
    assert len(peer_edges) == 1 and peer_edges[0].props.get("extra") == "kept"
    assert not any(e.props.get("line_number") == 99 for e in refs)
    # The recreated edge lost the stale extra prop.
    recreated = [
        e for e in refs
        if e.start == caller and e.end == target
        and e.props.get("line_number") == 13
    ]
    assert len(recreated) == 1 and "extra" not in recreated[0].props
    # CALLS edge untouched.
    assert any(e.type == "CALLS" for e in result.edges().values())


def test_rerun_is_idempotent(tmp_path: Path) -> None:
    root, index = _fixture(tmp_path)
    peer_path = (tmp_path / "peer.py").resolve()
    view = _pre_stage_view(root, peer_path)

    first, _ = _run_native(view, root, index)
    second, _ = _run_native(first, root, index)
    assert publish.normalize_view(second) == publish.normalize_view(first)


def test_edge_order_does_not_change_result(tmp_path: Path) -> None:
    root, index = _fixture(tmp_path)
    peer_path = (tmp_path / "peer.py").resolve()
    # Rebuild an equivalent graph with opposite op order; edge keys make
    # the view canonical, and the stage must not depend on iteration order.
    view = _pre_stage_view(root, peer_path)
    reordered = _pre_stage_view(root, peer_path, reverse=True)
    result_a, _ = _run_native(view, root, index)
    result_b, _ = _run_native(reordered, root, index)
    assert publish.normalize_view(result_b) == publish.normalize_view(result_a)


def test_missing_scip_context_raises(tmp_path: Path) -> None:
    root, _index_unused = _fixture(tmp_path)
    view = _pre_stage_view(root, (tmp_path / "peer.py").resolve())
    with pytest.raises(ValueError, match="scip"):
        run_sequential(
            view,
            [DeriveReferences()],
            StageContext(root=root),
            available=_AVAILABLE,
        )


def test_pipeline_rebuild_runs_references_without_scratch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pipeline.main has no scratch wiring left; references runs natively."""
    import inspect

    assert "scratch_driver_factory" not in inspect.signature(
        pipeline.main
    ).parameters
    assert "legacy_bridge" not in inspect.signature(pipeline.main).parameters
