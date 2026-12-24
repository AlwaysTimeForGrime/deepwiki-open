"""Slice 9: graph-native CPG stage parity with the legacy writer."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, NamedTuple, cast

import pytest

from cerberus_bench.reflex import cpg as cpg_mod
from cerberus_bench.reflex import pipeline, publish
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.pipeline.runner import (
    SEED_ARTIFACTS,
    run_sequential,
)
from cerberus_bench.reflex.app.pipeline.stages import (
    DeriveCpg,
    derive_cpg as derive_cpg_mod,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.helpers.cpg import (
    DEF_TYPES,
    ContainRow,
    DefLabel,
    _def_line,
    _enclosing_def_parents,
    _label_of,
)
from cerberus_bench.reflex.helpers.sources import (
    DEF_TYPES as SOURCE_DEF_TYPES,
    AbsPosixPath,
    DefNode,
)
from cerberus_bench.reflex.model.graph.changes import Op, UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import (
    Edge,
    NodeKey,
    SymbolKey,
    symbol_key,
)
from cerberus_bench.reflex.model.pipeline.stage import StageContext, StageResult
from cerberus_bench.reflex.publish import read_view, write_view
from support.relate_legacy import connect_legacy_relate
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index

_CPG_AVAILABLE = SEED_ARTIFACTS | {
    "context",
    "enrich",
    "external",
    "stubresolve",
    "structure",
}

ALPHA_PY = (
    "class Widget:\n"          # 1
    "    def render(self):\n"  # 2
    "        return self\n"    # 3
    "\n"                      # 4
    "    def make(self):\n"    # 5
    "        return Widget()\n"  # 6
    "\n"                      # 7
    "def build():\n"          # 8
    "    def helper():\n"     # 9
    "        return 1\n"      # 10
    "    return helper()\n"   # 11
    "\n"                      # 12
    "async def afetch():\n"   # 13
    "    return None\n"       # 14
)

BETA_PY = (
    "class Ambig:\n"          # 1
    "    def meth(self):\n"   # 2
    "        pass\n"          # 3
    "\n"                      # 4
    "class Thing:\n"          # 5
    "    pass\n"              # 6
    "\n"                      # 7
    "def uses():\n"           # 8
    "    return Ambig()\n"    # 9
)

GAMMA_PY = (
    "class Ambig:\n"          # 1
    "    pass\n"              # 2
    "\n"                      # 3
    "def gamma_fn():\n"       # 4
    "    return Ambig()\n"    # 5
)

DELTA_PY = (
    "def cross():\n"          # 1
    "    return Ambig()\n"    # 2
    "\n"                      # 3
    "def annotated():\n"      # 4
    "    return Thing()\n"    # 5
    "\n"                      # 6
    "def literal():\n"        # 7
    "    return \"x\"\n"      # 8
)

# A sibling directory whose name extends the root's path prefix. The legacy
# file scan uses the unprefixed root, so these files *are* scanned for
# containment candidates, but the CONTAINS delete scope requires root + "/",
# so their def -> def edges are outside it: MERGE matches surviving edges
# (SET via only) or creates new ones without clearing stale siblings.
EVIL_PY = (
    "class Evil:\n"           # 1
    "    def inner(self):\n"  # 2
    "        pass\n"          # 3
    "\n"                      # 4
    "    def sibling(self):\n"  # 5
    "        pass\n"          # 6
)

FILES = {
    "alpha.py": ALPHA_PY,
    "beta.py": BETA_PY,
    "gamma.py": GAMMA_PY,
    "delta.py": DELTA_PY,
}


def _write_fixture(root: Path) -> None:
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    # The prefix-sibling tree lives next to ``root``, not inside it.
    evil = root.parent / (root.name + "_evil")
    evil.mkdir(parents=True, exist_ok=True)
    (evil / "evil.py").write_text(EVIL_PY, encoding="utf-8")


def _file(path: str) -> UpsertNode:
    return UpsertNode(
        ("File", path), frozenset({"File"}), {"path": path}
    )


def _fn(name: str, path: str, line: int, occ: int = 0, **props: Any) -> UpsertNode:
    return UpsertNode(
        symbol_key("Function", name, path, line=line, occ=occ),
        frozenset({"Function"}),
        {
            "name": name,
            "path": path,
            "line_number": line,
            "occurrence_index": occ,
            "end_line": line + 2,
            **props,
        },
    )


def _cls(name: str, path: str, line: int, occ: int = 0, **props: Any) -> UpsertNode:
    return UpsertNode(
        symbol_key("Class", name, path, line=line, occ=occ),
        frozenset({"Class"}),
        {
            "name": name,
            "path": path,
            "line_number": line,
            "occurrence_index": occ,
            "end_line": line + 4,
            **props,
        },
    )


def _pre_cpg_view(root: Path) -> GraphView:
    """Graph state immediately before the cpg writer runs."""
    a = AbsPosixPath((root / "alpha.py").as_posix())
    b = AbsPosixPath((root / "beta.py").as_posix())
    g = AbsPosixPath((root / "gamma.py").as_posix())
    d = AbsPosixPath((root / "delta.py").as_posix())

    ops: list[Op] = []

    def add(op: Op) -> None:
        ops.append(op)

    for path in (a, b, g, d):
        add(_file(path))

    # alpha.py defs. ``build`` has a same-(path, line) shadow node to
    # exercise source fan-out; ``Widget`` has an occurrence-1 duplicate to
    # exercise target fan-out.
    add(_cls("Widget", a, 1))
    add(_cls("Widget", a, 1, occ=1))
    add(
        _fn(
            "render",
            a,
            2,
            signature='render(self) -> "Widget"',
        )
    )
    add(
        _fn(
            "make",
            a,
            5,
            signature="make(self) -> Widget | None",
        )
    )
    add(_fn("build", a, 8, signature="build() -> list[Widget]"))
    add(_fn("build_shadow", a, 8, occ=1, signature="build() -> list[Widget]"))
    add(_fn("helper", a, 9, signature="helper() -> Widget"))
    add(_fn("afetch", a, 13, signature="afetch() -> pkg.Thing"))
    add(_fn("fetch_ext", a, 15, signature="fetch_ext() -> ExtWidget"))
    add(_fn("plain", a, 17))  # no signature prop -> skipped
    add(_fn("nosig", a, 19, signature="nosig()"))  # no return annotation

    # beta.py defs.
    add(_cls("Ambig", b, 1))
    add(_fn("meth", b, 2))
    add(_cls("Thing", b, 5))
    add(_fn("uses", b, 8, signature="uses() -> Ambig"))

    # gamma.py defs.
    add(_cls("Ambig", g, 1))
    add(_fn("gamma_fn", g, 4, signature="gamma_fn() -> Thing"))

    # delta.py defs: Ambig resolves ambiguously (beta + gamma, no same-file).
    add(_fn("cross", d, 1, signature="cross() -> Ambig"))
    add(
        _fn(
            "annotated",
            d,
            4,
            signature="annotated() -> Annotated[Thing, 'meta']",
        )
    )
    add(_fn("literal", d, 7, signature="literal() -> Literal['x']"))

    # Prefix-sibling tree (``proj_evil`` next to ``proj``): scanned for
    # containment candidates but outside the CONTAINS delete scope.
    e = AbsPosixPath((root.parent / (root.name + "_evil") / "evil.py").as_posix())
    add(_file(e))
    add(_cls("Evil", e, 1))
    add(_fn("inner", e, 2))
    add(_fn("sibling", e, 5))
    evil_cls = symbol_key("Class", "Evil", e, 1, 0)
    evil_inner = symbol_key("Function", "inner", e, 2, 0)
    evil_sibling = symbol_key("Function", "sibling", e, 5, 0)
    evil_ghost = symbol_key("Function", "evil_ghost", e, 9, 0)
    add(_fn("evil_ghost", e, 9))
    # Surviving edge: MERGE matches it and SETs via, preserving other props.
    add(
        UpsertEdge(
            ("CONTAINS", evil_cls, evil_inner, 0),
            "CONTAINS",
            evil_cls,
            evil_inner,
            {"via": "ast-cpg", "extra": "keep"},
        )
    )
    # Untouched edge: not an AST pair and outside the delete scope.
    add(
        UpsertEdge(
            ("CONTAINS", evil_cls, evil_ghost, 0),
            "CONTAINS",
            evil_cls,
            evil_ghost,
            {"via": "old-stale"},
        )
    )

    # External nodes. ``returns`` on externals is parsed by the legacy
    # writer but never yields type refs (the annotation Expression is not
    # unwrapped), so these produce no EVAL_TYPE edges — parity, not a fix.
    add(
        UpsertNode(
            ("ExternalClass", "ExtWidget"),
            frozenset({"ExternalClass"}),
            {"name": "ExtWidget", "qualified_name": "ext.ExtWidget"},
        )
    )
    add(
        UpsertNode(
            ("ExternalClass", "ExtProducer"),
            frozenset({"ExternalClass"}),
            {
                "name": "ExtProducer",
                "qualified_name": "ext.ExtProducer",
                "returns": "Widget",
            },
        )
    )
    add(
        UpsertNode(
            ("ExternalFunction", "ext.returns_widget"),
            frozenset({"ExternalFunction"}),
            {
                "qualified_name": "ext.returns_widget",
                "name": "returns_widget",
                "returns": "ExtWidget",
            },
        )
    )

    # Pre-existing CONTAINS edges that must survive or be rebuilt:
    # - File -> def containment is not this writer's delete scope.
    # - A stale def -> def edge under the root is deleted and not rebuilt.
    # - A peer-root def -> def edge is outside the delete scope.
    render_key = symbol_key("Function", "render", a, 2, 0)
    make_key = symbol_key("Function", "make", a, 5, 0)
    widget_key = symbol_key("Class", "Widget", a, 1, 0)
    build_key = symbol_key("Function", "build", a, 8, 0)
    helper_key = symbol_key("Function", "helper", a, 9, 0)
    add(
        UpsertEdge(
            ("CONTAINS", ("File", a), render_key, 0),
            "CONTAINS",
            ("File", a),
            render_key,
            {},
        )
    )
    add(
        UpsertEdge(
            ("CONTAINS", widget_key, make_key, 0),
            "CONTAINS",
            widget_key,
            make_key,
            {"via": "ast-cpg", "stale": True},
        )
    )
    add(
        UpsertEdge(
            ("CONTAINS", build_key, helper_key, 0),
            "CONTAINS",
            build_key,
            helper_key,
            {"via": "ast-cpg"},
        )
    )
    stale_parent = symbol_key("Function", "ghost_parent", a, 50, 0)
    stale_child = symbol_key("Function", "ghost_child", a, 51, 0)
    add(_fn("ghost_parent", a, 50))
    add(_fn("ghost_child", a, 51))
    add(
        UpsertEdge(
            ("CONTAINS", stale_parent, stale_child, 0),
            "CONTAINS",
            stale_parent,
            stale_child,
            {"via": "ast-cpg"},
        )
    )

    # Peer-root facts: outside the file scan and the CONTAINS delete scope,
    # but EVAL_TYPE derivation is graph-wide.
    peer = AbsPosixPath("/peer/x.py")
    peer_cls = symbol_key("Class", "PeerCls", peer, 1, 0)
    peer_fn = symbol_key("Function", "peer_fn", peer, 2, 0)
    peer_eval = symbol_key("Function", "peer_eval", peer, 4, 0)
    add(_file(peer))
    add(_cls("PeerCls", peer, 1))
    add(_fn("peer_fn", peer, 2))
    add(_fn("peer_eval", peer, 4, signature="peer_eval() -> Thing"))
    add(
        UpsertEdge(
            ("CONTAINS", peer_cls, peer_fn, 0),
            "CONTAINS",
            peer_cls,
            peer_fn,
            {"via": "ast-cpg", "extra": "keep"},
        )
    )
    add(
        UpsertEdge(
            ("CONTAINS", ("File", peer), peer_fn, 0),
            "CONTAINS",
            ("File", peer),
            peer_fn,
            {},
        )
    )

    # Stale EVAL_TYPE edges: graph-wide delete clears them; only current
    # derivations are rebuilt.
    stale_src = symbol_key("Function", "stale_fn", a, 60, 0)
    stale_tgt = symbol_key("Class", "Stale", a, 61, 0)
    add(_fn("stale_fn", a, 60))
    add(_cls("Stale", a, 61))
    add(
        UpsertEdge(
            ("EVAL_TYPE", stale_src, stale_tgt, 0),
            "EVAL_TYPE",
            stale_src,
            stale_tgt,
            {
                "via": "return-annotation",
                "annotation": "Stale",
                "type_role": "direct",
                "resolution_tier": 1,
            },
        )
    )
    add(
        UpsertEdge(
            ("EVAL_TYPE", peer_eval, stale_tgt, 0),
            "EVAL_TYPE",
            peer_eval,
            stale_tgt,
            {
                "via": "return-annotation",
                "annotation": "Stale",
                "type_role": "direct",
                "resolution_tier": 1,
            },
        )
    )

    # A non-CPG edge type must be untouched.
    add(
        UpsertEdge(
            ("CALLS", build_key, helper_key, 11, 11),
            "CALLS",
            build_key,
            helper_key,
            {"line_number": 11, "call_col": 11},
        )
    )

    # Deliberately unordered ops: identity is by key, not insertion order.
    ops.reverse()
    return GraphView.empty().apply(*ops)


def _run_legacy(view: GraphView, root: Path) -> GraphView:
    with connect_legacy_relate(":memory:") as driver:
        write_view(view, driver)
        status = cpg_mod.main(["--root", str(root), "--write"], graph_driver=driver)
        assert status == 0
        return read_view(driver)


def _run_native(view: GraphView, root: Path) -> GraphView:
    result, _timings = run_sequential(
        view,
        [DeriveCpg()],
        StageContext(root=root),
        available=_CPG_AVAILABLE,
    )
    return result


def _edges_of(view: GraphView, edge_type: str) -> list[Edge]:
    return [e for e in view.edges().values() if e.type == edge_type]


class _DefRow(NamedTuple):
    parent_label: DefLabel | None
    parent_name: str | None
    child_label: DefLabel
    child_name: str | None
    child_line: int | None


def test_enclosing_def_parents_preserves_traversal_order() -> None:
    tree = ast.parse(
        "class Outer:\n"
        "    async def method(self):\n"
        "        def inner():\n"
        "            pass\n"
        "    class Nested:\n"
        "        async def deep(self):\n"
        "            pass\n"
        "async def top():\n"
        "    def nested():\n"
        "        pass\n"
    )

    def describe(parent: DefNode | None, child: DefNode) -> _DefRow:
        return _DefRow(
            None if parent is None else _label_of(parent),
            None if parent is None else getattr(parent, "name", None),
            _label_of(child),
            getattr(child, "name", None),
            _def_line(child),
        )

    assert [
        describe(parent, child)
        for parent, child in _enclosing_def_parents(tree)
    ] == [
        (None, None, "Class", "Outer", 1),
        ("Class", "Outer", "Function", "method", 2),
        ("Function", "method", "Function", "inner", 3),
        ("Class", "Outer", "Class", "Nested", 5),
        ("Class", "Nested", "Function", "deep", 6),
        (None, None, "Function", "top", 8),
        ("Function", "top", "Function", "nested", 9),
    ]


class _CpgResult(list[dict[str, AbsPosixPath]]):
    def consume(self) -> None:
        return None


class _RecordedCall(NamedTuple):
    query: str
    params: dict[str, Any]


class _RecordingCpgSession:
    def __init__(
        self, calls: list[_RecordedCall], files: list[AbsPosixPath]
    ) -> None:
        self._calls: list[_RecordedCall] = calls
        self._files: list[AbsPosixPath] = files

    def run(self, query: str, **params: Any) -> _CpgResult:
        self._calls.append(_RecordedCall(query, params))
        if "WHERE f.path STARTS WITH $root RETURN f.path AS path" in query:
            return _CpgResult({"path": path} for path in self._files)
        return _CpgResult()

    def __enter__(self) -> _RecordingCpgSession:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _RecordingCpgDriver:
    def __init__(self, files: list[AbsPosixPath]) -> None:
        self.calls: list[_RecordedCall] = []
        self._files: list[AbsPosixPath] = files

    def session(self) -> _RecordingCpgSession:
        return _RecordingCpgSession(self.calls, self._files)

    def close(self) -> None:
        return None


def test_cpg_contains_write_order_matches_native_stage(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    root.mkdir()
    path = AbsPosixPath((root / "sample.py").as_posix())
    (root / "sample.py").write_text(
        "class Outer:\n"
        "    async def method(self):\n"
        "        def inner():\n"
        "            pass\n"
        "    class Nested:\n"
        "        async def deep(self):\n"
        "            pass\n",
        encoding="utf-8",
    )

    ops: list[UpsertNode | UpsertEdge] = [
        _file(path),
        _cls("Outer", path, 1),
        _fn("method", path, 2),
        _fn("inner", path, 3),
        _cls("Nested", path, 5),
        _fn("deep", path, 6),
    ]
    view = GraphView.empty().apply(*ops)

    result = DeriveCpg().run(view, StageContext(root=root))
    native_pairs: list[tuple[NodeKey, NodeKey]] = [
        (op.start, op.end)
        for op in result.ops
        if isinstance(op, UpsertEdge) and op.type == "CONTAINS"
    ]
    expected_keys: list[tuple[SymbolKey, SymbolKey]] = [
        (("Class", "Outer", path, 1, 0), ("Function", "method", path, 2, 0)),
        (("Function", "method", path, 2, 0), ("Function", "inner", path, 3, 0)),
        (("Class", "Outer", path, 1, 0), ("Class", "Nested", path, 5, 0)),
        (("Class", "Nested", path, 5, 0), ("Function", "deep", path, 6, 0)),
    ]
    assert native_pairs == expected_keys

    driver = _RecordingCpgDriver([path])
    assert cpg_mod.main(["--root", str(root), "--write"], graph_driver=driver) == 0
    legacy_rows: list[ContainRow] = [
        cast(ContainRow, call.params)
        for call in driver.calls
        if "MERGE (p)-[e:CONTAINS]" in call.query
    ]
    assert legacy_rows == [
        {
            "ppath": path, "pline": 1, "plabel": "Class",
            "cpath": path, "cline": 2, "clabel": "Function",
        },
        {
            "ppath": path, "pline": 2, "plabel": "Function",
            "cpath": path, "cline": 3, "clabel": "Function",
        },
        {
            "ppath": path, "pline": 1, "plabel": "Class",
            "cpath": path, "cline": 5, "clabel": "Class",
        },
        {
            "ppath": path, "pline": 5, "plabel": "Class",
            "cpath": path, "cline": 6, "clabel": "Function",
        },
    ]


def test_cpg_helpers_tolerate_synthesized_defs_without_lineno(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = ast.FunctionDef(
        name="child", args=ast.arguments(), body=[], decorator_list=[]
    )
    parent = ast.ClassDef(
        name="Synth", bases=[], keywords=[], body=[child], decorator_list=[]
    )
    tree = ast.Module(body=[parent], type_ignores=[])

    assert DEF_TYPES is SOURCE_DEF_TYPES
    pairs = list(_enclosing_def_parents(tree))
    assert [
        (parent_node is None, _label_of(child_node))
        for parent_node, child_node in pairs
    ] == [(True, "Class"), (False, "Function")]
    assert _def_line(parent) is None
    assert _def_line(child) is None

    rows: list[tuple[int | None, int | None]] = []
    for parent_node, child_node in pairs:
        if parent_node is None:
            continue
        pline, cline = _def_line(parent_node), _def_line(child_node)
        if pline is None or cline is None:
            continue
        rows.append((pline, cline))
    assert rows == []

    root = (tmp_path / "proj").resolve()
    root.mkdir()
    path = AbsPosixPath((root / "sample.py").as_posix())
    (root / "sample.py").write_text(
        "class Synth:\n    def child(self):\n        pass\n", encoding="utf-8"
    )
    def synthesized_tree(_path: Path) -> ast.Module:
        return tree

    monkeypatch.setattr(cpg_mod, "parse_python_ast", synthesized_tree)
    monkeypatch.setattr(derive_cpg_mod, "parse_python_ast", synthesized_tree)

    result = DeriveCpg().run(
        GraphView.empty().apply(_file(path)), StageContext(root=root)
    )
    assert result.meta["cpg"]["containment"] == 0
    assert not [
        op
        for op in result.ops
        if isinstance(op, UpsertEdge) and op.type == "CONTAINS"
    ]

    driver = _RecordingCpgDriver([path])
    assert cpg_mod.main(["--root", str(root), "--write"], graph_driver=driver) == 0
    assert not [
        call
        for call in driver.calls
        if "MERGE (p)-[e:CONTAINS]" in call.query
    ]


def test_derive_cpg_matches_legacy_writer(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_cpg_view(root)

    reference = _run_legacy(view, root)
    result = _run_native(view, root)

    assert publish.normalize_view(result) == publish.normalize_view(reference)


def test_derive_cpg_writes_expected_edges(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_cpg_view(root)
    result, timings = run_sequential(
        view,
        [DeriveCpg()],
        StageContext(root=root),
        available=_CPG_AVAILABLE,
    )
    assert "cpg" in timings

    a = AbsPosixPath((root / "alpha.py").as_posix())
    b = AbsPosixPath((root / "beta.py").as_posix())
    g = AbsPosixPath((root / "gamma.py").as_posix())
    d = AbsPosixPath((root / "delta.py").as_posix())
    e_path = AbsPosixPath(
        (root.parent / (root.name + "_evil") / "evil.py").as_posix()
    )
    peer = AbsPosixPath("/peer/x.py")

    edges = result.edges()

    def node_key(
        label: DefLabel, name: str, path: str, *, line: int, occ: int = 0
    ) -> SymbolKey:
        return symbol_key(label, name, path, line=line, occ=occ)

    contains = _edges_of(result, "CONTAINS")
    contains_pairs: set[tuple[NodeKey, NodeKey]] = {
        (e.start, e.end) for e in contains
    }

    # AST def-in-def containment, fan-out over duplicate Class occurrences.
    widget0 = node_key("Class", "Widget", a, line=1)
    widget1 = node_key("Class", "Widget", a, line=1, occ=1)
    render = node_key("Function", "render", a, line=2)
    make = node_key("Function", "make", a, line=5)
    build = node_key("Function", "build", a, line=8)
    build_shadow = node_key("Function", "build_shadow", a, line=8, occ=1)
    helper = node_key("Function", "helper", a, line=9)
    for parent in (widget0, widget1):
        for child in (render, make):
            assert (parent, child) in contains_pairs
    # The (path, line) shadow node is also a MATCH candidate parent.
    assert (build, helper) in contains_pairs
    assert (build_shadow, helper) in contains_pairs
    # Stale ghost containment under the root is gone.
    ghost_parent = node_key("Function", "ghost_parent", a, line=50)
    ghost_child = node_key("Function", "ghost_child", a, line=51)
    assert (ghost_parent, ghost_child) not in contains_pairs
    # File -> def and peer-root containment survive untouched.
    assert (("File", a), render) in contains_pairs
    peer_cls = node_key("Class", "PeerCls", peer, line=1)
    peer_fn = node_key("Function", "peer_fn", peer, line=2)
    assert (peer_cls, peer_fn) in contains_pairs
    peer_edge = next(
        e
        for e in contains
        if e.start == peer_cls and e.end == peer_fn
    )
    assert peer_edge.props["extra"] == "keep"
    # Prefix-sibling containment: the file scan sees ``proj_evil`` (the
    # unprefixed root matches), but the delete scope requires root + "/".
    # The surviving edge is MERGE-matched: via is SET, other props kept.
    evil_edge = next(
        e
        for e in contains
        if e.start == ("Class", "Evil", e_path, 1, 0)
        and e.end == ("Function", "inner", e_path, 2, 0)
    )
    assert evil_edge.props["via"] == "ast-cpg"
    assert evil_edge.props["extra"] == "keep"
    # A candidate pair with no surviving edge is created fresh.
    assert (
        ("Class", "Evil", e_path, 1, 0),
        ("Function", "sibling", e_path, 5, 0),
    ) in contains_pairs
    # A non-AST-pair edge outside the delete scope is untouched.
    evil_ghost_edge = next(
        e
        for e in contains
        if e.start == ("Class", "Evil", e_path, 1, 0)
        and e.end == ("Function", "evil_ghost", e_path, 9, 0)
    )
    assert evil_ghost_edge.props["via"] == "old-stale"
    # Every cpg-written CONTAINS edge carries via='ast-cpg'.
    for e in contains:
        if e.start in (widget0, widget1, build):
            assert e.props.get("via") == "ast-cpg"

    eval_edges = _edges_of(result, "EVAL_TYPE")
    eval_pairs: dict[tuple[NodeKey, NodeKey], Edge] = {
        (e.start, e.end): e for e in eval_edges
    }

    ext_widget = ("ExternalClass", "ExtWidget")

    # Direct role, quoted forward reference unparsed by ast.
    render_edge = eval_pairs.get((render, widget0))
    assert render_edge is not None
    assert render_edge.props["via"] == "return-annotation"
    assert render_edge.props["type_role"] == "direct"
    assert render_edge.props["resolution_tier"] == 1
    assert render_edge.props["annotation"] == "'Widget'"
    # Union member role.
    make_edge = eval_pairs.get((make, widget0))
    assert make_edge is not None
    assert make_edge.props["type_role"] == "union"
    # Generic element role; the ``list`` head itself does not resolve.
    build_edge = eval_pairs.get((build, widget0))
    assert build_edge is not None
    assert build_edge.props["type_role"] == "type_arg"
    # Same-(path, line) source fan-out reaches the shadow node too.
    assert (build_shadow, widget0) in eval_pairs
    # Nested function source.
    assert (helper, widget0) in eval_pairs
    # Cross-file fallback: afetch -> pkg.Thing resolves to beta's Thing.
    thing = node_key("Class", "Thing", b, line=5)
    afetch = node_key("Function", "afetch", a, line=13)
    afetch_edge = eval_pairs.get((afetch, thing))
    assert afetch_edge is not None
    # Same-file preference: uses -> beta's Ambig, not gamma's.
    ambig_b = node_key("Class", "Ambig", b, line=1)
    ambig_g = node_key("Class", "Ambig", g, line=1)
    uses = node_key("Function", "uses", b, line=8)
    assert (uses, ambig_b) in eval_pairs
    assert (uses, ambig_g) not in eval_pairs
    # gamma_fn -> Thing has no same-file candidate; the unique internal
    # class wins over the ExternalClass-free candidate set.
    gamma_fn = node_key("Function", "gamma_fn", g, line=4)
    assert (gamma_fn, thing) in eval_pairs
    # ``Widget`` is ambiguous for non-alpha sources: the occurrence-1
    # duplicate makes the candidate set non-unique, so nothing resolves.
    assert (gamma_fn, widget0) not in eval_pairs
    assert (gamma_fn, widget1) not in eval_pairs
    # Ambiguous Ambig from delta resolves to nothing.
    cross = node_key("Function", "cross", d, line=1)
    assert (cross, ambig_b) not in eval_pairs
    assert (cross, ambig_g) not in eval_pairs
    # ExternalClass target via unique-name fallback.
    fetch_ext = node_key("Function", "fetch_ext", a, line=15)
    assert (fetch_ext, ext_widget) in eval_pairs
    # Annotated[T, ...] keeps the inner type at direct role.
    annotated_fn = node_key("Function", "annotated", d, line=4)
    annotated_edge = eval_pairs.get((annotated_fn, thing))
    assert annotated_edge is not None
    assert annotated_edge.props["type_role"] == "direct"
    # Literal[...] arguments are values, never types: no edges.
    literal_fn = node_key("Function", "literal", d, line=7)
    assert not any(e.start == literal_fn for e in eval_edges)
    # External ``returns`` sources yield no edges (legacy parity bug).
    ext_producer = ("ExternalClass", "ExtProducer")
    ext_func = ("ExternalFunction", "ext.returns_widget")
    assert not any(e.start == ext_producer for e in eval_edges)
    assert not any(e.start == ext_func for e in eval_edges)
    # Peer-root function participates in graph-wide EVAL_TYPE derivation.
    peer_eval = node_key("Function", "peer_eval", peer, line=4)
    assert (peer_eval, thing) in eval_pairs
    # Stale EVAL_TYPE edges are gone; the CALLS edge is untouched.
    stale_src = node_key("Function", "stale_fn", a, line=60)
    stale_tgt = node_key("Class", "Stale", a, line=61)
    assert (stale_src, stale_tgt) not in eval_pairs
    assert (peer_eval, stale_tgt) not in eval_pairs
    assert any(
        e.type == "CALLS" and e.start == build and e.end == helper
        for e in edges.values()
    )
    # The occurrence-1 Widget duplicate receives the same fan-out.
    assert (render, widget1) in eval_pairs


def test_derive_cpg_rerun_is_idempotent(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_cpg_view(root)

    once = _run_native(view, root)
    twice = _run_native(once, root)
    assert publish.normalize_view(twice) == publish.normalize_view(once)


def test_derive_cpg_failure_applies_no_stage_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A mid-run failure must expose no partial writes."""
    import cerberus_bench.reflex.app.pipeline.stages.derive_cpg as derive_cpg

    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_cpg_view(root)

    def boom(_path: Path) -> None:
        raise RuntimeError("ast parse failed")

    monkeypatch.setattr(derive_cpg, "parse_python_ast", boom)
    with pytest.raises(RuntimeError, match="ast parse failed"):
        run_sequential(
            view,
            [DeriveCpg()],
            StageContext(root=root),
            available=_CPG_AVAILABLE,
        )
    # The input view is untouched: the stale EVAL_TYPE edges survive.
    stale_src = ("Function", "stale_fn", (root / "alpha.py").as_posix(), 60, 0)
    stale_tgt = ("Class", "Stale", (root / "alpha.py").as_posix(), 61, 0)
    assert any(
        e.start == stale_src and e.end == stale_tgt
        for e in _edges_of(view, "EVAL_TYPE")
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


def test_cpg_stage_failure_leaves_target_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args, target = _publish_args(tmp_path)

    def boom(
        self: DeriveCpg, graph: GraphView, context: StageContext
    ) -> StageResult:
        raise RuntimeError("cpg derivation failed")

    monkeypatch.setattr(DeriveCpg, "run", boom)
    with pytest.raises(RuntimeError, match="cpg derivation failed"):
        pipeline.main(
            args,
            decoder=PyreflyScipDecoder(),
            graph_store=RelateStore(),
        )
    assert target.read_bytes() == b"existing snapshot"
