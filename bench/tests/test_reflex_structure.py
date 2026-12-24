"""Slice 7: graph-native structure stage parity with the legacy writer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.reflex import publish, structure as structure_mod
from cerberus_bench.reflex.app.pipeline.runner import (
    SEED_ARTIFACTS,
    run_sequential,
)
from cerberus_bench.reflex.app.pipeline.stages import DeriveStructure
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import NodeKey
from cerberus_bench.reflex.model.pipeline.stage import StageContext
from cerberus_bench.reflex.model.scip.index import (
    UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
)
from cerberus_bench.reflex.publish import read_view, write_view
from support.relate_legacy import connect_legacy_relate

P = "scip-python python . . "
VALUE_ERROR = "scip-python python python-stdlib 3.14 builtins/ValueError#"

_STRUCTURE_AVAILABLE = SEED_ARTIFACTS | {
    "calls",
    "enrich",
    "imports",
    "params",
    "external",
    "external_scip",
    "stubresolve",
    "spans",
}

# (relpath, text) — line numbers below are 1-based and must match the text.
FILES: dict[str, str] = {
    "pkg/__init__.py": '"""Package root."""\n',
    "pkg/decor.py": "def logged(fn):\n    return fn\n\n\ndef mark(cls):\n    return cls\n",
    "pkg/base.py": (
        "class Registry:\n"
        "    _registry = {}\n"
        "\n"
        "    def __init_subclass__(cls, **kwargs):\n"
        "        super().__init_subclass__(**kwargs)\n"
        "        guard = getattr(cls, \"kind\", None)\n"
        "        if guard is not None:\n"
        "            cls._registry[guard] = cls\n"
        "\n"
        "    @classmethod\n"
        "    def create(cls, kind):\n"
        "        return cls._registry[kind]()\n"
    ),
    "pkg/impl.py": (
        "from pkg.base import Registry\n"
        "from pkg.decor import logged, mark\n"
        "\n"
        "\n"
        "class LocalErr(Exception):\n"
        "    pass\n"
        "\n"
        "\n"
        "class Alpha(Registry):\n"
        "    kind = \"alpha\"\n"
        "\n"
        "    def create(self, kind):\n"
        "        def helper():\n"
        "            return kind\n"
        "        return super().create(kind)\n"
        "\n"
        "\n"
        "class Beta(Registry):\n"
        "    kind = \"beta\"\n"
        "\n"
        "\n"
        "class Delta(Alpha):\n"
        "    kind = \"delta\"\n"
        "\n"
        "\n"
        "@logged\n"
        "def make_alpha():\n"
        "    raise LocalErr(\"bad\")\n"
        "\n"
        "\n"
        "@mark\n"
        "class Gamma(Registry):\n"
        "    kind = \"gamma\"\n"
        "\n"
        "\n"
        "def raise_builtin():\n"
        "    raise ValueError(\"nope\")\n"
        "\n"
        "\n"
        "def outer():\n"
        "    def inner():\n"
        "        pass\n"
        "    return inner\n"
    ),
    "pkg/sub/__init__.py": '"""Sub package."""\n',
    "pkg/sub/leaf.py": (
        "from extmod import Base\n"
        "\n"
        "\n"
        "class ExtChild(Base):\n"
        "    def close(self):\n"
        "        pass\n"
    ),
}


def _write_fixture(root: Path) -> None:
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _occ(roles: int, symbol: str, line0: int, col0: int, col1: int) -> ScipOccurrence:
    return ScipOccurrence(
        symbol=symbol, symbol_roles=roles, range=(line0, col0, col1)
    )


def _index(root: Path) -> ScipIndex:
    """Minimal SCIP index: defs for resolve targets, refs at use sites."""
    logged = f"{P}pkg/decor/logged()."
    mark = f"{P}pkg/decor/mark()."
    local_err = f"{P}pkg/impl/LocalErr#"
    docs = [
        ScipDocument(relative_path=rel, language="python",
                     position_encoding=UTF32_CODE_UNIT_OFFSET_FROM_LINE_START)
        for rel in FILES
    ]
    by_path = {doc.relative_path: doc for doc in docs}
    # occurrences are immutable tuples on frozen dataclasses; rebuild docs.
    occs: dict[str, list[ScipOccurrence]] = {rel: [] for rel in FILES}
    # Definition occurrences (role 1) for symbols resolve() can land on.
    occs["pkg/decor.py"] += [
        _occ(1, logged, 0, 4, 10),   # def logged  (line 1)
        _occ(1, mark, 4, 4, 8),      # def mark    (line 5)
    ]
    occs["pkg/impl.py"] += [
        _occ(1, local_err, 4, 6, 13),  # class LocalErr (line 5)
    ]
    # Reference occurrences (role 0) at decorator and raise positions.
    occs["pkg/impl.py"] += [
        _occ(0, logged, 25, 1, 7),     # @logged      (line 26)
        _occ(0, mark, 30, 1, 5),       # @mark        (line 31)
        _occ(0, local_err, 27, 10, 18),  # raise LocalErr (line 28)
        _occ(0, VALUE_ERROR, 36, 10, 20),  # raise ValueError (line 37)
    ]
    documents = tuple(
        ScipDocument(
            relative_path=doc.relative_path,
            language=doc.language,
            position_encoding=doc.position_encoding,
            occurrences=tuple(occs[doc.relative_path]),
        )
        for doc in docs
    )
    return ScipIndex(
        metadata=ScipMetadata(project_root=root.as_uri()),
        documents=documents,
    )


def _fn(
    name: str, path: str, line: int, end: int, **props: Any
) -> tuple[NodeKey, UpsertNode]:
    key: NodeKey = ("Function", name, path, line, 0)
    node_props: dict[str, Any] = {
        "name": name,
        "path": path,
        "line_number": line,
        "end_line": end,
        **props,
    }
    return key, UpsertNode(key, frozenset({"Function"}), node_props)


def _cls(
    name: str, path: str, line: int, end: int
) -> tuple[NodeKey, UpsertNode]:
    key: NodeKey = ("Class", name, path, line, 0)
    return key, UpsertNode(
        key,
        frozenset({"Class"}),
        {"name": name, "path": path, "line_number": line, "end_line": end},
    )


def _inherits(child: NodeKey, parent: NodeKey) -> UpsertEdge:
    return UpsertEdge(
        ("INHERITS", child, parent, 0),
        "INHERITS",
        child,
        parent,
        {"source": "scip-enrich"},
    )


def _pre_structure_view(root: Path) -> GraphView:
    """Graph state immediately before the structure writer runs."""
    ops: list[UpsertNode | UpsertEdge] = []

    def add(op: UpsertNode | UpsertEdge) -> None:
        ops.append(op)

    # File nodes for every indexed document.
    for rel in FILES:
        path = (root / rel).as_posix()
        add(
            UpsertNode(
                ("File", path),
                frozenset({"File"}),
                {"path": path, "name": Path(rel).name, "language": "python"},
            )
        )

    decor = (root / "pkg/decor.py").as_posix()
    base = (root / "pkg/base.py").as_posix()
    impl = (root / "pkg/impl.py").as_posix()
    leaf = (root / "pkg/sub/leaf.py").as_posix()

    # pkg/decor.py functions.
    for fn_name, line, end in (("logged", 1, 2), ("mark", 5, 6)):
        _k, op = _fn(fn_name, decor, line, end)
        add(op)

    # pkg/base.py: Registry class + methods.
    registry_key, op = _cls("Registry", base, 1, 12)
    add(op)
    for name, line, end, arity, params in (
        ("__init_subclass__", 4, 8, 2, "cls,kwargs"),
        ("create", 11, 12, 2, "cls,kind"),
    ):
        _k, op = _fn(name, base, line, end, arity=arity, params=params)
        add(op)

    # pkg/impl.py classes.
    class_keys: dict[str, NodeKey] = {}
    for name, line, end in (
        ("LocalErr", 5, 6),
        ("Alpha", 9, 15),
        ("Beta", 18, 19),
        ("Delta", 22, 23),
        ("Gamma", 32, 33),
    ):
        key, op = _cls(name, impl, line, end)
        class_keys[name] = key
        add(op)
    # pkg/impl.py functions (module-level + nested + method).
    func_specs = [
        ("helper", 13, 14, 0, None),          # nested inside Alpha.create
        ("create", 12, 15, 2, "self,kind"),   # Alpha.create override
        ("make_alpha", 27, 28, 0, None),
        ("raise_builtin", 36, 37, 0, None),
        ("outer", 40, 43, 0, None),
        ("inner", 41, 42, 0, None),
    ]
    for name, line, end, arity, params in func_specs:
        props: dict[str, Any] = {}
        if arity:
            props["arity"] = arity
            props["params"] = params
        key: NodeKey = ("Function", name, impl, line, 0)
        add(
            UpsertNode(
                key,
                frozenset({"Function"}),
                {
                    "name": name,
                    "path": impl,
                    "line_number": line,
                    "end_line": end,
                    **props,
                },
            )
        )

    # pkg/sub/leaf.py: external-ancestor class + method.
    ext_child_key, op = _cls("ExtChild", leaf, 4, 6)
    add(op)
    _k, op = _fn("close", leaf, 5, 6, arity=1, params="self")
    add(op)

    # External stubs: qualified ExternalClass + matching ExternalFunction.
    ext_class_key = ("ExternalClass", "Base")
    add(
        UpsertNode(
            ext_class_key,
            frozenset({"ExternalClass"}),
            {"name": "Base", "qualified_name": "extmod.Base"},
        )
    )
    ext_fn_key = ("ExternalFunction", "extmod.Base.close")
    add(
        UpsertNode(
            ext_fn_key,
            frozenset({"ExternalFunction"}),
            {
                "qualified_name": "extmod.Base.close",
                "name": "close",
                "arity": 1,
            },
        )
    )

    # INHERITS edges (enrich output): child -> parent.
    for child_name in ("Alpha", "Beta", "Gamma"):
        add(_inherits(class_keys[child_name], registry_key))
    add(_inherits(class_keys["Delta"], class_keys["Alpha"]))
    add(_inherits(ext_child_key, ext_class_key))

    return GraphView.empty().apply(*ops)


def _run_legacy(view: GraphView, root: Path, index: ScipIndex) -> GraphView:
    with connect_legacy_relate(":memory:") as driver:
        write_view(view, driver)
        status = structure_mod.main(
            ["--root", str(root), "--write"],
            graph_driver=driver,
            scip_index=index,
        )
        assert status == 0
        return read_view(driver)


def _run_native(view: GraphView, root: Path, index: ScipIndex) -> GraphView:
    result, _timings = run_sequential(
        view,
        [DeriveStructure()],
        StageContext(root=root, scip=index),
        available=_STRUCTURE_AVAILABLE,
    )
    return result


def test_derive_structure_matches_legacy_writer(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    index = _index(root)
    view = _pre_structure_view(root)

    reference = _run_legacy(view, root, index)
    result = _run_native(view, root, index)

    assert publish.normalize_view(result) == publish.normalize_view(reference)

    nodes = result.nodes()
    modules = {
        key: node for key, node in nodes.items() if "Module" in node.labels
    }
    module_names = {node.props["name"] for node in modules.values()}
    assert module_names == {
        "pkg",
        "pkg.decor",
        "pkg.base",
        "pkg.impl",
        "pkg.sub",
        "pkg.sub.leaf",
    }
    pkg = next(n for n in modules.values() if n.props["name"] == "pkg")
    assert pkg.props["is_package"] is True
    sub = next(n for n in modules.values() if n.props["name"] == "pkg.sub")
    assert sub.props["is_package"] is True
    leaf_mod = next(
        n for n in modules.values() if n.props["name"] == "pkg.sub.leaf"
    )
    assert leaf_mod.props["is_package"] is False

    edges = result.edges()
    contains = [e for e in edges.values() if e.type == "CONTAINS"]
    module_to_module = [
        e for e in contains if "Module" in nodes[e.start].labels
    ]
    assert module_to_module, "expected Module->Module CONTAINS edges"

    decorated = [e for e in edges.values() if e.type == "DECORATED_BY"]
    assert len(decorated) == 2
    raises = [e for e in edges.values() if e.type == "RAISES"]
    assert len(raises) == 2

    declares = [e for e in edges.values() if e.type == "DECLARES"]
    # Registry->__init_subclass__, Registry->create, Alpha->create,
    # ExtChild->close; Alpha->helper is excluded (nested inside create).
    assert len(declares) == 4

    overrides = [e for e in edges.values() if e.type == "OVERRIDES"]
    sources = {e.props["source"] for e in overrides}
    assert "inherits+declares+signature" in sources
    assert "inherits+external-signature" in sources
    internal = [
        e for e in overrides if e.props["source"] == "inherits+declares+signature"
    ]
    assert len(internal) == 1
    assert internal[0].props["sig_compatible"] is False

    registered = [e for e in edges.values() if e.type == "REGISTERED_IN"]
    dispatches = [e for e in edges.values() if e.type == "DISPATCHES_TO"]
    # Alpha, Beta, Gamma, Delta (transitive via Alpha) all register.
    assert len(registered) == 4
    assert len(dispatches) == 4
    assert all(e.props["registry"] == "_registry" for e in registered)
    assert all(e.props["source"] == "ast" for e in registered)
    assert all(
        e.props["confidence"] == "over-approximation" for e in dispatches
    )


def test_derive_structure_rerun_is_idempotent(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    index = _index(root)
    view = _pre_structure_view(root)

    once = _run_native(view, root, index)
    twice = _run_native(once, root, index)
    assert publish.normalize_view(twice) == publish.normalize_view(once)


def test_derive_structure_preserves_foreign_root_edges(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    index = _index(root)
    view = _pre_structure_view(root)

    foreign_path = "/elsewhere/other.py"
    foreign_owner = ("Function", "f", foreign_path, 1, 0)
    foreign_target = ("Class", "E", foreign_path, 3, 0)
    view = view.apply(
        UpsertNode(foreign_owner, frozenset({"Function"}), {
            "name": "f", "path": foreign_path, "line_number": 1,
            "end_line": 2,
        }),
        UpsertNode(foreign_target, frozenset({"Class"}), {
            "name": "E", "path": foreign_path, "line_number": 3,
            "end_line": 4,
        }),
        # DECORATED_BY/RAISES under another root survive the scoped deletes.
        UpsertEdge(("DECORATED_BY", foreign_owner, foreign_target, 0),
                   "DECORATED_BY", foreign_owner, foreign_target,
                   {"source": "old", "count": 9, "lines": [1]}),
        UpsertEdge(("RAISES", foreign_owner, foreign_target, 0),
                   "RAISES", foreign_owner, foreign_target,
                   {"source": "old", "count": 9, "lines": [1]}),
        # DECLARES/OVERRIDES are graph-wide recomputes: pre-existing edges are
        # cleared and re-derived, so a bogus foreign DECLARES disappears.
        UpsertEdge(("DECLARES", foreign_target, foreign_owner, 0),
                   "DECLARES", foreign_target, foreign_owner,
                   {"source": "ast-span"}),
        # Repository->File CONTAINS shares the type and file endpoint with
        # Module->File but must survive the module-link rewrite.
        UpsertEdge(("repo-contains",), "CONTAINS",
                   ("Repository", "/repo"),
                   ("File", (root / "pkg/impl.py").as_posix()), {}),
    )

    result = _run_native(view, root, index)
    edges = result.edges()
    foreign_decorated = [
        e for e in edges.values()
        if e.type == "DECORATED_BY"
        and e.start == foreign_owner
        and e.end == foreign_target
    ]
    assert len(foreign_decorated) == 1
    assert foreign_decorated[0].props["source"] == "old"
    foreign_raises = [
        e for e in edges.values()
        if e.type == "RAISES"
        and e.start == foreign_owner
        and e.end == foreign_target
    ]
    assert len(foreign_raises) == 1
    # The foreign DECLARES edge was wiped by the graph-wide recompute and not
    # re-derived (the foreign class does not enclose the foreign function's
    # span in a way that produces a pair — E is at line 3, f at line 1).
    assert not any(
        e.type == "DECLARES" and e.start == foreign_target for e in edges.values()
    )
    # Repository->File CONTAINS is untouched by the Module->File rewrite.
    repo_contains = [
        e for e in edges.values()
        if e.type == "CONTAINS" and e.start == ("Repository", "/repo")
    ]
    assert len(repo_contains) == 1


def test_derive_structure_requires_scip(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    _write_fixture(root)
    view = _pre_structure_view(root)
    with pytest.raises(ValueError, match="scip"):
        run_sequential(
            view,
            [DeriveStructure()],
            StageContext(root=root),
            available=_STRUCTURE_AVAILABLE,
        )
