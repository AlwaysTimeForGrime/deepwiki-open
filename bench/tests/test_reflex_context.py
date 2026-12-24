"""Slice 8: graph-native context stage parity with the legacy writer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.reflex import context as context_mod
from cerberus_bench.reflex import pipeline, publish
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.pipeline.runner import (
    SEED_ARTIFACTS,
    run_sequential,
)
from cerberus_bench.reflex.app.pipeline.stages import DeriveContext
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import NodeKey
from cerberus_bench.reflex.model.pipeline.stage import StageContext
from cerberus_bench.reflex.publish import read_view, write_view
from support.relate_legacy import connect_legacy_relate
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index

_CONTEXT_AVAILABLE = SEED_ARTIFACTS | {
    "chunks",
    "calls",
    "external",
    "external_scip",
    "spans",
}

ALPHA_PY = (
    '"""Alpha module."""\n'
    "\n"
    "class Greeter:\n"
    '    """Greeter docs."""\n'
    "    def hello(self, name):\n"
    '        """Say hi."""\n'
    '        return f"hi {name}"\n'
    "\n"
    "    async def wave(self):\n"
    "        return None\n"
    "\n"
    "def top_level(x: int) -> str:\n"
    '    """Top docs."""\n'
    "    def inner():\n"
    "        return x\n"
    "    return str(inner())\n"
    "\n"
    "# trailing note\n"
)

BETA_PY = (
    "def helper():\n"
    '    """' + "D" * 600 + '"""\n'
    "    return 1\n"
    "\n"
    "def caller():\n"
    "    return helper()\n"
)

GAMMA_PY = 'def helper():\n    return "gamma"\n'

FILES = {"alpha.py": ALPHA_PY, "beta.py": BETA_PY, "gamma.py": GAMMA_PY}


def _write_fixture(root: Path) -> None:
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _fn(name: str, path: str, line: int, **props: Any) -> tuple[NodeKey, UpsertNode]:
    key: NodeKey = ("Function", name, path, line, 0)
    node_props: dict[str, Any] = {
        "name": name,
        "path": path,
        "line_number": line,
        "end_line": line + 2,
        **props,
    }
    return key, UpsertNode(key, frozenset({"Function"}), node_props)


def _cls(name: str, path: str, line: int, end: int) -> UpsertNode:
    key: NodeKey = ("Class", name, path, line, 0)
    return UpsertNode(
        key,
        frozenset({"Class"}),
        {"name": name, "path": path, "line_number": line, "end_line": end},
    )


def _chunk(
    path: str, index: int, start: int, end: int, text: str, **props: Any
) -> UpsertNode:
    key: NodeKey = ("Chunk", path, index)
    node_props: dict[str, Any] = {
        "path": path,
        "chunk_index": index,
        "start_line": start,
        "end_line": end,
        "relative_path": Path(path).name,
        "text": text,
        "variant": "cast",
        **props,
    }
    return UpsertNode(key, frozenset({"Chunk"}), node_props)


def _chunk_of(chunk_key: NodeKey, func_key: NodeKey) -> UpsertEdge:
    return UpsertEdge(
        ("CHUNK_OF", chunk_key, func_key, 0),
        "CHUNK_OF",
        chunk_key,
        func_key,
        {},
    )


def _calls(caller: NodeKey, callee: NodeKey, line: int, col: int) -> UpsertEdge:
    return UpsertEdge(
        ("CALLS", caller, callee, line, col),
        "CALLS",
        caller,
        callee,
        {"line_number": line, "call_col": col, "source": "test"},
    )


def _calls_external(
    caller: NodeKey, callee: NodeKey, line: int, col: int, source: str
) -> UpsertEdge:
    return UpsertEdge(
        ("CALLS_EXTERNAL", caller, callee, line, col, source),
        "CALLS_EXTERNAL",
        caller,
        callee,
        {"line_number": line, "call_col": col, "source": "test"},
    )


def _pre_context_view(root: Path) -> GraphView:
    """Graph state immediately before the context writer runs."""
    a = (root / "alpha.py").as_posix()
    b = (root / "beta.py").as_posix()
    g = (root / "gamma.py").as_posix()

    # Function nodes. beta's ghost has no AST row (line 3 is ``return 1``)
    # so its pre-set signature/docstring must survive untouched.
    hello: NodeKey = ("Function", "hello", a, 5, 0)
    wave: NodeKey = ("Function", "wave", a, 9, 0)
    top: NodeKey = ("Function", "top_level", a, 12, 0)
    inner: NodeKey = ("Function", "inner", a, 14, 0)
    helper_b: NodeKey = ("Function", "helper", b, 1, 0)
    ghost: NodeKey = ("Function", "ghost", b, 3, 0)
    caller: NodeKey = ("Function", "caller", b, 5, 0)
    helper_g: NodeKey = ("Function", "helper", g, 1, 0)
    stub_keys: list[NodeKey] = []

    ops: list[UpsertNode | UpsertEdge] = []

    def add(op: UpsertNode | UpsertEdge) -> None:
        ops.append(op)

    for key, node in (
        _fn("hello", a, 5),
        _fn("wave", a, 9),
        _fn("top_level", a, 12),
        _fn("inner", a, 14),
        _fn("helper", b, 1),
        (
            ghost,
            UpsertNode(
                ghost,
                frozenset({"Function"}),
                {
                    "name": "ghost",
                    "path": b,
                    "line_number": 3,
                    "end_line": 4,
                    "signature": "legacy_sig()",
                    "docstring": "old docs",
                },
            ),
        ),
        _fn("caller", b, 5),
        _fn("helper", g, 1),
        # Callee stubs: unique names, no AST rows, never CHUNK_OF-linked.
        *(_fn(f"c{i + 1:02d}", b, 10 + i) for i in range(12)),
        _fn("Base.__init__", b, 30),
        _fn("len", a, 25),
    ):
        add(node)
        name = node.props["name"]
        if isinstance(name, str) and "c" == name[:1] and name[1:].isdigit():
            stub_keys.append(key)

    add(_cls("Greeter", a, 3, 10))

    # ExternalFunction stubs for CALLS_EXTERNAL endpoints.
    for qn in ("json.dumps", "ext.ghost", "ext.thing"):
        key: NodeKey = ("ExternalFunction", qn)
        add(
            UpsertNode(
                key,
                frozenset({"ExternalFunction"}),
                {"qualified_name": qn, "name": qn.split(".")[-1]},
            )
        )

    # Chunks: four in alpha (sibling windows), one each in beta/gamma.
    a0: NodeKey = ("Chunk", a, 0)
    a1: NodeKey = ("Chunk", a, 1)
    a2: NodeKey = ("Chunk", a, 2)
    a3: NodeKey = ("Chunk", a, 3)
    b0: NodeKey = ("Chunk", b, 0)
    g0: NodeKey = ("Chunk", g, 0)
    for op in (
        _chunk(a, 0, 1, 2, "alpha header"),
        _chunk(a, 1, 6, 7, "hello body"),
        _chunk(a, 2, 12, 16, "top level"),
        _chunk(a, 3, 17, 18, "trailer"),
        _chunk(b, 0, 1, 6, "beta body"),
        _chunk(g, 0, 1, 2, "gamma body"),
    ):
        add(op)

    # CHUNK_OF attribution.
    for chunk_key, func_key in (
        (a0, hello),      # name only: feeds neighbours' before/after
        (a1, hello),      # outer scope inside Greeter
        (a2, top),
        (a2, inner),
        (a3, wave),       # outer scope, no class
        (b0, helper_b),
        (b0, ghost),      # unmatched signature -> fallback to stored prop
        (b0, caller),
        (g0, helper_g),
    ):
        add(_chunk_of(chunk_key, func_key))

    # CALLS / CALLS_EXTERNAL edges.
    for i, stub in enumerate(stub_keys):
        add(_calls(caller, stub, 30 + i, 4))
    add(_calls(caller, ("Function", "Base.__init__", b, 30, 0), 43, 4))
    add(_calls_external(caller, ("ExternalFunction", "ext.thing"), 44, 4, "ext"))
    add(_calls(top, helper_b, 20, 4))
    add(_calls(top, helper_b, 21, 4))  # repeated callee name
    add(_calls(top, wave, 22, 4))
    add(_calls(top, ("Function", "Base.__init__", b, 30, 0), 23, 4))
    add(_calls(inner, ("Function", "len", a, 25, 0), 24, 8))
    add(_calls_external(top, ("ExternalFunction", "json.dumps"), 25, 8, "ext"))
    add(_calls_external(inner, ("ExternalFunction", "ext.ghost"), 26, 8, "ext"))

    # Foreign-root facts that must survive untouched.
    foreign_chunk: NodeKey = ("Chunk", "/peer/other.py", 0)
    foreign_func: NodeKey = ("Function", "f", "/peer/x.py", 1, 0)
    add(
        UpsertNode(
            foreign_chunk,
            frozenset({"Chunk"}),
            {
                "path": "/peer/other.py",
                "chunk_index": 0,
                "start_line": 1,
                "end_line": 2,
                "relative_path": "other.py",
                "text": "foreign",
                "context": "OLD",
                "scope": "OLD",
            },
        )
    )
    add(
        UpsertNode(
            foreign_func,
            frozenset({"Function"}),
            {
                "name": "f",
                "path": "/peer/x.py",
                "line_number": 1,
                "end_line": 2,
                "signature": "old_sig()",
                "docstring": "old",
            },
        )
    )
    add(_chunk_of(foreign_chunk, foreign_func))
    add(_calls(foreign_func, foreign_func, 5, 0))

    # Deliberately unordered ops: identity is by key, not insertion order.
    ops.reverse()
    return GraphView.empty().apply(*ops)


def _run_legacy(view: GraphView, root: Path, siblings: int) -> GraphView:
    with connect_legacy_relate(":memory:") as driver:
        write_view(view, driver)
        status = context_mod.main(
            ["--root", str(root), "--siblings", str(siblings), "--write"],
            graph_driver=driver,
        )
        assert status == 0
        return read_view(driver)


def _run_native(view: GraphView, root: Path, siblings: int) -> GraphView:
    result, _timings = run_sequential(
        view,
        [DeriveContext(siblings=siblings)],
        StageContext(root=root),
        available=_CONTEXT_AVAILABLE,
    )
    return result


@pytest.mark.parametrize("siblings", [0, 1, 2])
def test_derive_context_matches_legacy_writer(
    tmp_path: Path, siblings: int
) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_context_view(root)

    reference = _run_legacy(view, root, siblings)
    result = _run_native(view, root, siblings)

    assert publish.normalize_view(result) == publish.normalize_view(reference)


def test_derive_context_writes_expected_properties(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_context_view(root)
    result, timings = run_sequential(
        view,
        [DeriveContext()],
        StageContext(root=root),
        available=_CONTEXT_AVAILABLE,
    )
    assert "context" in timings

    nodes = result.nodes()
    a = (root / "alpha.py").as_posix()
    b = (root / "beta.py").as_posix()
    g = (root / "gamma.py").as_posix()

    def props(path: str, index: int) -> dict[str, Any]:
        return dict(nodes[("Chunk", path, index)].props)

    # Signatures and docstrings landed on matched Function nodes.
    hello = nodes[("Function", "hello", a, 5, 0)].props
    assert hello["signature"] == "hello(self, name)"
    assert hello["docstring"] == "Say hi."
    wave = nodes[("Function", "wave", a, 9, 0)].props
    assert wave["signature"] == "wave(self)"
    # Empty collected docstring is written, not left absent.
    assert wave["docstring"] == ""
    top = nodes[("Function", "top_level", a, 12, 0)].props
    assert top["signature"] == "top_level(x: int) -> str"
    # Docstrings truncate at 500 characters.
    helper = nodes[("Function", "helper", b, 1, 0)].props
    assert helper["docstring"] == "D" * 500
    # Unmatched function keeps its stored signature/docstring.
    ghost = nodes[("Function", "ghost", b, 3, 0)].props
    assert ghost["signature"] == "legacy_sig()"
    assert ghost["docstring"] == "old docs"

    # Chunk context fields.
    a1 = props(a, 1)
    assert a1["scope"] == "Greeter > hello"
    assert a1["defines"] == []
    assert a1["uses"] == []
    assert "# Scope: Greeter > hello" in a1["context"]
    assert a1["contextual_text"].startswith(a1["context"] + "\n\n")
    assert a1["contextual_text"].endswith("hello body")

    a2 = props(a, 2)
    assert a2["defines"] == ["top_level(x: int) -> str", "inner()"]
    # Sorted callee names, deduped, dunder filtered, capped at ten.
    assert a2["uses"] == ["helper", "json.dumps", "wave", "ext.ghost", "len"]
    assert "# Defines: top_level(x: int) -> str, inner()" in a2["context"]
    assert (
        "# Uses: helper, json.dumps, wave, ext.ghost, len" in a2["context"]
    )
    assert "# After: wave" in a2["context"]
    assert "# Before: hello" in a2["context"]

    b0 = props(b, 0)
    assert b0["defines"] == ["helper()", "legacy_sig()", "caller()"]
    assert b0["uses"] == [f"c{i:02d}" for i in range(1, 11)]

    g0 = props(g, 0)
    assert g0["defines"] == ["helper()"]
    assert g0["scope"] == ""
    assert g0["uses"] == []

    # Sibling windows at the default of one.
    assert props(a, 0)["after_names"] == ["hello"]
    assert props(a, 0)["before_names"] == []
    assert props(a, 1)["before_names"] == ["hello"]
    assert props(a, 1)["after_names"] == ["top_level", "inner"]
    assert props(a, 2)["before_names"] == ["hello"]
    assert props(a, 2)["after_names"] == ["wave"]
    assert props(a, 3)["before_names"] == ["top_level", "inner"]
    assert props(a, 3)["after_names"] == []

    # Foreign-root chunk and function are untouched.
    foreign_chunk = nodes[("Chunk", "/peer/other.py", 0)].props
    assert foreign_chunk["context"] == "OLD"
    foreign_func = nodes[("Function", "f", "/peer/x.py", 1, 0)].props
    assert foreign_func["signature"] == "old_sig()"
    assert foreign_func["docstring"] == "old"

    meta = result.meta["context"]
    assert isinstance(meta, dict)
    assert meta["signatures"] == 7
    assert meta["chunks"] == 6
    assert meta["defines"] == 3
    assert meta["scope"] == 2
    assert meta["uses"] == 2
    assert meta["siblings"] == 4


def test_derive_context_sibling_windows(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_context_view(root)

    wide = _run_native(view, root, 2)
    a = (root / "alpha.py").as_posix()
    a2 = wide.nodes()[("Chunk", a, 2)].props
    # Two neighbours back reaches chunk 0's hello link as well.
    assert a2["before_names"] == ["hello", "hello"]
    a1 = wide.nodes()[("Chunk", a, 1)].props
    assert a1["after_names"] == ["top_level", "inner", "wave"]

    none = _run_native(view, root, 0)
    a2_none = none.nodes()[("Chunk", a, 2)].props
    assert a2_none["before_names"] == []
    assert a2_none["after_names"] == []
    context_text = a2_none["context"]
    assert isinstance(context_text, str)
    assert "# Before:" not in context_text
    assert "# After:" not in context_text


def test_derive_context_rerun_is_idempotent(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_context_view(root)

    once = _run_native(view, root, 1)
    twice = _run_native(once, root, 1)
    assert publish.normalize_view(twice) == publish.normalize_view(once)


def test_chunk_context_failure_applies_no_stage_changes(
    tmp_path: Path,
) -> None:
    """A failure after signature extraction must expose no partial writes."""
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_context_view(root)
    a = (root / "alpha.py").as_posix()
    hello = ("Function", "hello", a, 5, 0)
    bad_chunk = ("Chunk", a, 9)
    view = view.apply(
        UpsertNode(
            bad_chunk,
            frozenset({"Chunk"}),
            {
                "path": a,
                "chunk_index": 9,
                "start_line": "bogus",
                "end_line": 9,
                "relative_path": "alpha.py",
                "text": "bad",
            },
        ),
        _chunk_of(bad_chunk, hello),
    )

    with pytest.raises(TypeError):
        run_sequential(
            view,
            [DeriveContext()],
            StageContext(root=root),
            available=_CONTEXT_AVAILABLE,
        )
    # The input view is untouched: no signature props were applied.
    node = view.nodes()[("Function", "hello", a, 5, 0)]
    assert "signature" not in node.props
    assert "docstring" not in node.props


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


def test_context_stage_failure_leaves_target_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args, target = _publish_args(tmp_path)

    def boom(self: DeriveContext, graph: GraphView, context: StageContext) -> None:
        raise RuntimeError("context derivation failed")

    monkeypatch.setattr(DeriveContext, "run", boom)
    with pytest.raises(RuntimeError, match="context derivation failed"):
        pipeline.main(
            args,
            decoder=PyreflyScipDecoder(),
            graph_store=RelateStore(),
        )
    assert target.read_bytes() == b"existing snapshot"
