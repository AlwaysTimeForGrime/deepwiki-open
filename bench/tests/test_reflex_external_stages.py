"""Slice 11: graph-native external_scip + stubresolve stages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.reflex import external_scip as external_scip_mod
from cerberus_bench.reflex import pipeline, publish, stubresolve as stubresolve_mod
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.pipeline.runner import SEED_ARTIFACTS, run_sequential
from cerberus_bench.reflex.app.pipeline.stages import (
    DeriveExternalScip,
    DeriveStubResolve,
)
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
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index

_AVAILABLE = SEED_ARTIFACTS

# ``é`` is one UTF-32 unit but two UTF-8 bytes: the ``ext_fn`` token sits at
# char col 13 / byte col 14 on the last line, exercising position conversion.
ALPHA_SRC = (
    "def caller(x):\n"
    "    w = Widget()\n"
    "    return ext_fn(x) + w.render(1)\n"
    "def other_caller():\n"
    '    s = "é"; ext_fn(1)\n'
)

FAKEPKG = "fakepkg"
EXT_FN = f"scip-python python {FAKEPKG} 1.0 {FAKEPKG}/ext_fn()."
WIDGET = f"scip-python python {FAKEPKG} 1.0 {FAKEPKG}/Widget#"
RENDER = f"scip-python python {FAKEPKG} 1.0 {FAKEPKG}/Widget#render()."
# Callable descriptor that resolves to a ClassDef -> ExternalClass.
FACTORY = f"scip-python python {FAKEPKG} 1.0 {FAKEPKG}/Factory()."
GHOST = "scip-python python ghostpkg 9.9 ghostpkg/nope()."

STUB_SRC = '''\
class Widget:
    def render(self, mode):
        return mode


class Factory:
    pass


def ext_fn(a, b=1, *args, key=None, **kw):
    return a
'''


def _index(root: Path) -> ScipIndex:
    occurrences = (
        # ``Widget()`` — class descriptor: noncallable for external_scip,
        # resolved as ExternalClass by stubresolve.
        ScipOccurrence(symbol=WIDGET, symbol_roles=0, range=(1, 8, 14)),
        # ``ext_fn(x)`` — call site at line 3, col 11.
        ScipOccurrence(symbol=EXT_FN, symbol_roles=0, range=(2, 11, 17)),
        # ``w.render(1)`` — attribute call; ``render`` token at col 25.
        ScipOccurrence(symbol=RENDER, symbol_roles=0, range=(2, 25, 31)),
        # ``ext_fn(1)`` on the non-ASCII line: SCIP col 13 (char units).
        ScipOccurrence(symbol=EXT_FN, symbol_roles=0, range=(4, 13, 19)),
        # Non-call positions still feed stubresolve's symbol collection.
        ScipOccurrence(symbol=FACTORY, symbol_roles=0, range=(4, 4, 11)),
        ScipOccurrence(symbol=GHOST, symbol_roles=0, range=(4, 4, 20)),
    )
    return ScipIndex(
        metadata=ScipMetadata(project_root=root.as_uri()),
        documents=(
            ScipDocument(
                relative_path="alpha.py",
                language="python",
                position_encoding=UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
                occurrences=occurrences,
                symbols=(),
            ),
        ),
    )


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path, ScipIndex]:
    """Project root with alpha.py, a stub site-packages dir, empty typeshed."""
    root = (tmp_path / "proj").resolve()
    root.mkdir(parents=True)
    (root / "alpha.py").write_text(ALPHA_SRC, encoding="utf-8")
    site = tmp_path / "site-packages"
    pkg = site / FAKEPKG
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(STUB_SRC, encoding="utf-8")
    # Unparseable .pyi shadows nothing: candidate order tries it first,
    # parse fails, and resolution falls through to __init__.py.
    (site / f"{FAKEPKG}.pyi").write_text("def broken(:\n", encoding="utf-8")
    typeshed = tmp_path / "typeshed"
    typeshed.mkdir()
    return root, site, typeshed, _index(root)


def _fn(name: str, path: str, line: int, occ: int = 0, **props: Any) -> UpsertNode:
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


def _extfn(qual: str, **props: Any) -> UpsertNode:
    return UpsertNode(
        ("ExternalFunction", qual),
        frozenset({"ExternalFunction"}),
        {"qualified_name": qual, **props},
    )


def _edge(kind: str, start: NodeKey, end: NodeKey, key: str, **props: Any) -> UpsertEdge:
    return UpsertEdge((kind, key), kind, start, end, props)


def _pre_stage_view(root: Path) -> GraphView:
    """Post-local-stages graph: callers, stale edges, LSP edges, externals."""
    apath = (root / "alpha.py").as_posix()
    other_path = "/other/place.py"
    caller = ("Function", "caller", apath, 1, 0)
    caller_dup = ("Function", "caller", apath, 1, 1)
    other_caller = ("Function", "other_caller", apath, 4, 0)
    other = ("Function", "caller", other_path, 5, 0)
    ext_fn = ("ExternalFunction", f"{FAKEPKG}.ext_fn")
    render = ("ExternalFunction", f"{FAKEPKG}.Widget.render")
    widget = ("ExternalClass", "Widget")
    stale = ("ExternalFunction", f"{FAKEPKG}.gone")

    ops: list[Op] = [
        _fn("caller", apath, 1),
        _fn("caller", apath, 1, occ=1),
        _fn("other_caller", apath, 4),
        _fn("caller", other_path, 5),
        # Pre-existing ExternalFunction with stale signature props —
        # stubresolve must overwrite params and *remove* returns.
        _extfn(
            f"{FAKEPKG}.ext_fn",
            name="ext_fn",
            module=FAKEPKG,
            lang="python",
            params=["old"],
            returns="int",
            arity=1,
        ),
        _extfn(f"{FAKEPKG}.Widget.render", name="render"),
        # LSP-created ExternalClass enriched in place by stubresolve;
        # carries a ``returns`` prop the class row must null out.
        UpsertNode(
            widget,
            frozenset({"ExternalClass"}),
            {
                "name": "Widget",
                "module": "lsp.module",
                "qualified_name": "lsp.Widget",
                "returns": "stale",
                "bases": ["OldBase"],
            },
        ),
        _extfn(stale[1], name="gone"),
    ]

    # Stale SCIP edge under root with an extra prop: deleted then recreated
    # fresh (the extra prop is lost, exactly like legacy delete+MERGE).
    ops.append(
        _edge(
            "CALLS_EXTERNAL",
            caller,
            ext_fn,
            "stale-scip",
            line_number=3,
            call_col=11,
            source="pyrefly-scip-external",
            extra="lost",
        )
    )
    # LSP-sourced edge at identical coordinates: survives the delete and
    # stays parallel to the recreated SCIP edge.
    ops.append(
        _edge(
            "CALLS_EXTERNAL",
            caller,
            ext_fn,
            "lsp",
            line_number=3,
            call_col=11,
            source="pyrefly-lsp-call-hierarchy",
        )
    )
    # Out-of-root SCIP edge: outside the delete scope, untouched.
    ops.append(
        _edge(
            "CALLS_EXTERNAL",
            other,
            ext_fn,
            "foreign-scip",
            line_number=3,
            call_col=11,
            source="pyrefly-scip-external",
        )
    )
    # Stale SCIP edge to a symbol with no current observation: deleted,
    # never recreated.
    ops.append(
        _edge(
            "CALLS_EXTERNAL",
            caller,
            stale,
            "stale-target",
            line_number=9,
            call_col=1,
            source="pyrefly-scip-external",
        )
    )
    ops.reverse()
    return GraphView.empty().apply(*ops)


def _run_native(
    view: GraphView, root: Path, index: ScipIndex, site: Path
) -> tuple[GraphView, dict[str, float]]:
    return run_sequential(
        view,
        [
            DeriveExternalScip(),
            DeriveStubResolve(roots=[(site, False)]),
        ],
        StageContext(root=root, scip=index),
        available=_AVAILABLE,
    )


def _run_legacy(
    view: GraphView, root: Path, index: ScipIndex, site: Path, typeshed: Path
) -> GraphView:
    with connect_legacy_relate(":memory:") as driver:
        publish.write_view(view, driver)
        status = external_scip_mod.main(
            ["--root", str(root), "--write"],
            graph_driver=driver,
            scip_index=index,
        )
        assert status == 0
        status = stubresolve_mod.main(
            [
                "--root",
                str(root),
                "--write",
                "--site-packages",
                str(site),
                "--typeshed",
                str(typeshed),
            ],
            graph_driver=driver,
            scip_index=index,
        )
        assert status == 0
        return publish.read_view(driver)


def _edges_of(view: GraphView, kind: str) -> list[Edge]:
    return [e for e in view.edges().values() if e.type == kind]


def test_both_stages_match_legacy_writers(tmp_path: Path) -> None:
    root, site, typeshed, index = _fixture(tmp_path)
    view = _pre_stage_view(root)

    legacy_view = _run_legacy(view, root, index, site, typeshed)
    result, timings = _run_native(view, root, index, site)

    assert "external_scip" in timings and "stubresolve" in timings
    assert publish.normalize_view(result) == publish.normalize_view(legacy_view)

    # Meta reports carry the legacy counters.
    scip_meta = result.meta["external_scip"]
    assert isinstance(scip_meta, dict)
    assert scip_meta["symbols"] == 2  # ext_fn + Widget#render
    assert scip_meta["call_sites"] == 3
    assert scip_meta["skipped_noncall"] == 1  # Widget# class descriptor
    # 2 callers x 2 caller-rows + 1 other_caller row.
    assert scip_meta["written"] == 5
    stub_meta = result.meta["stubresolve"]
    assert isinstance(stub_meta, dict)
    assert stub_meta["parsed"] == 5
    assert stub_meta["resolved"] == 4
    assert stub_meta["by_label"] == {"ExternalFunction": 2, "ExternalClass": 2}
    assert stub_meta["misses"] == {"ghostpkg": 1}
    assert stub_meta["miss_total"] == 1

    apath = (root / "alpha.py").as_posix()
    caller = ("Function", "caller", apath, 1, 0)
    caller_dup = ("Function", "caller", apath, 1, 1)
    ext_fn = ("ExternalFunction", f"{FAKEPKG}.ext_fn")

    # Fan-out: both same-(path,line,name) callers get an edge per row.
    ext_edges = [
        e
        for e in _edges_of(result, "CALLS_EXTERNAL")
        if e.end == ext_fn and e.start in (caller, caller_dup)
    ]
    assert len(ext_edges) == 3  # 2 scip edges + 1 pre-existing lsp edge
    scip_edges = [e for e in ext_edges if e.props.get("source") == "pyrefly-scip-external"]
    assert {e.start for e in scip_edges} == {caller, caller_dup}
    assert all(
        e.props["line_number"] == 3 and e.props["call_col"] == 11
        for e in scip_edges
    )
    # The recreated SCIP edge lost the stale ``extra`` prop.
    assert all("extra" not in e.props for e in scip_edges)

    # Stubresolve props landed; stale ``returns`` was removed, ``params``
    # overwritten — including on the LSP-created ExternalClass.
    nodes = result.nodes()
    fn = nodes[ext_fn]
    assert fn.props["params"] == ["a", "b"]
    assert fn.props["arity"] == 2
    assert fn.props["n_defaults"] == 1
    assert fn.props["kwonly"] == ["key"]
    assert fn.props["vararg"] is True and fn.props["varkw"] is True
    assert "returns" not in fn.props
    assert fn.props["dist"] == FAKEPKG and fn.props["version"] == "1.0"
    widget = nodes[("ExternalClass", "Widget")]
    assert widget.props["module"] == FAKEPKG
    assert widget.props["qualified_name"] == f"{FAKEPKG}.Widget"
    assert widget.props["bases"] == []
    assert "returns" not in widget.props
    render = nodes[("ExternalFunction", f"{FAKEPKG}.Widget.render")]
    assert render.props["params"] == ["mode"]
    assert render.props["arity"] == 1
    # Callable descriptor resolved to a ClassDef -> ExternalClass node.
    factory = nodes[("ExternalClass", "Factory")]
    assert factory.props["qualified_name"] == f"{FAKEPKG}.Factory"
    assert factory.props["bases"] == []

    # The non-ASCII call site landed at the UTF-32 column, not the byte col.
    oc = ("Function", "other_caller", apath, 4, 0)
    unicode_edges = [
        e
        for e in _edges_of(result, "CALLS_EXTERNAL")
        if e.start == oc and e.end == ext_fn
    ]
    assert len(unicode_edges) == 1
    assert unicode_edges[0].props["line_number"] == 5
    assert unicode_edges[0].props["call_col"] == 13

    # Stale target edge deleted; foreign edge preserved.
    gone = ("ExternalFunction", f"{FAKEPKG}.gone")
    assert not any(e.end == gone for e in _edges_of(result, "CALLS_EXTERNAL"))
    other = ("Function", "caller", "/other/place.py", 5, 0)
    foreign = [
        e
        for e in _edges_of(result, "CALLS_EXTERNAL")
        if e.start == other and e.end == ext_fn
    ]
    assert len(foreign) == 1
    assert foreign[0].props["source"] == "pyrefly-scip-external"


def test_native_rerun_is_idempotent(tmp_path: Path) -> None:
    root, site, _typeshed, index = _fixture(tmp_path)
    view = _pre_stage_view(root)

    first, _ = _run_native(view, root, index, site)
    second, _ = _run_native(first, root, index, site)
    assert publish.normalize_view(second) == publish.normalize_view(first)


def test_stub_roots_first_match_wins(tmp_path: Path) -> None:
    """Earlier stub roots shadow later ones for the same module."""
    root = (tmp_path / "proj").resolve()
    root.mkdir(parents=True)
    (root / "alpha.py").write_text(ALPHA_SRC, encoding="utf-8")
    site_a = tmp_path / "a"
    site_b = tmp_path / "b"
    stub = (
        "class Widget:\n"
        "    def render(self, mode):\n"
        "        return mode\n\n\n"
        "def ext_fn(a, b=1) -> {ret}:\n"
        "    return a\n"
    )
    for site, ret in ((site_a, "int"), (site_b, "str")):
        pkg = site / FAKEPKG
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text(stub.format(ret=ret), encoding="utf-8")
    index = _index(root)
    view = GraphView.empty().apply()

    result, _ = run_sequential(
        view,
        [DeriveStubResolve(roots=[(site_a, False), (site_b, False)])],
        StageContext(root=root, scip=index),
        available=_AVAILABLE,
    )
    node = result.nodes()[("ExternalFunction", f"{FAKEPKG}.ext_fn")]
    # First root's file wins: ``returns`` is "int", never site_b's "str".
    assert node.props["stub_path"] == (site_a / FAKEPKG / "__init__.py").as_posix()
    assert node.props["returns"] == "int"


def test_missing_scip_index_fails_stage(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    root.mkdir()
    view = GraphView.empty().apply()
    with pytest.raises(ValueError, match="scip"):
        run_sequential(
            view,
            [DeriveExternalScip()],
            StageContext(root=root),
            available=_AVAILABLE,
        )
    with pytest.raises(ValueError, match="scip"):
        run_sequential(
            view,
            [DeriveStubResolve()],
            StageContext(root=root),
            available=_AVAILABLE,
        )


def _publish_args(tmp_path: Path) -> tuple[list[str], Path]:
    root = FIXTURE.resolve()
    scip = tmp_path / "index.scip"
    write_index(scip, make_index(root))
    script = tmp_path / "lsp.json"
    script.write_text(json.dumps({"functions": {}}), encoding="utf-8")
    target = tmp_path / "base.rl"
    target.write_bytes(b"existing snapshot")
    return [
        "--root", str(root),
        "--scip", str(scip),
        "--lsp-script", str(script),
        "--target", str(target),
    ], target


@pytest.mark.parametrize(
    "stage_cls", [DeriveExternalScip, DeriveStubResolve]
)
def test_prefix_stage_failure_leaves_target_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage_cls: type,
) -> None:
    """A native prefix-stage failure leaves the published snapshot alone."""
    args, target = _publish_args(tmp_path)

    def boom(self: object, graph: GraphView, context: StageContext) -> None:
        raise RuntimeError("scip exploded")

    monkeypatch.setattr(stage_cls, "run", boom)
    with pytest.raises(RuntimeError, match="scip exploded"):
        pipeline.main(
            args,
            decoder=PyreflyScipDecoder(),
            graph_store=RelateStore(),
        )
    assert target.read_bytes() == b"existing snapshot"
