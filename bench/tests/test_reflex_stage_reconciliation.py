"""Slice 15: reconciliation, root normalization, manifest audit, portability.

Covers the remaining graph-native migration gates:

- ``scip-enrich`` ``INSTANTIATES``/``INHERITS`` reconciliation must delete
  stale edges even when the index yields zero replacement rows, preserving
  peer-root and other-provenance edges — in both the stage and the legacy
  writer.
- One root-resolution rule: ``StageContext``/``rebuild`` normalize ``root``
  once; stages consume the normalized path instead of re-joining ``REPO``.
- Stage manifests declare every artifact their graph reads consume
  (``callshape``/``context`` need ``external_scip``; ``cpg``/``structure``
  need ``stubresolve``; ``structure`` needs ``external_scip``; ``verify``
  needs ``external_scip`` + ``references``).
- The verifier's package rule treats top-level modules as package-less
  (``rpartition``), fixing ``from . import x`` corroboration.
- ``default_roots`` discovers both venv layouts (``Lib/site-packages`` and
  ``lib/pythonX.Y/site-packages``), and ``portable_normalized_view``
scrubs ``stub_path`` roots so relocated builds hash identically.
- ``stamp_revision`` now hashes ``portable_normalized_view`` instead of
  ``normalize_view`` — the payload no longer embeds checkout-absolute
  paths, so ``ReflexRevision`` hashes change once for every graph (the
  ``<typeshed>`` substitution itself already existed in the comparison
  path at HEAD). Recorded here per the slice-15 gate.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any, override

import pytest

from cerberus_bench.reflex import enrich as enrich_mod
from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex import publish
from cerberus_bench.reflex.helpers.stubresolve import default_roots
from cerberus_bench.reflex.helpers.verify import imported_modules, package_of
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.pipeline.runner import (
    SEED_ARTIFACTS,
    run_batches,
    run_sequential,
)
from cerberus_bench.reflex.app.pipeline.stages import (
    DeriveCallShapes,
    DeriveContext,
    DeriveCpg,
    DeriveExternalScip,
    DeriveReferences,
    DeriveStructure,
    DeriveStubResolve,
    DeriveVerify,
    EnrichInheritance,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.model.graph.canonical import portable_normalized_view
from cerberus_bench.reflex.model.graph.changes import Op, UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import NodeKey, symbol_key
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
)
from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol, Stage
from cerberus_bench.reflex.model.scip.index import (
    UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
)
from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.paths import REPO
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index


def _empty_index(root: Path) -> ScipIndex:
    """Valid-but-barren index: one document, zero occurrences/symbols.

    ``enrich_rows`` therefore yields no INSTANTIATES/INHERITS/external-base
    rows while the SCIP decoder still accepts the index (it rejects
    zero-document files).
    """
    return ScipIndex(
        metadata=ScipMetadata(project_root=root.as_uri()),
        documents=(
            ScipDocument(
                relative_path="alpha.py",
                language="python",
                position_encoding=UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
                occurrences=(),
                symbols=(),
            ),
        ),
    )


def _cls(name: str, path: str, line: int) -> NodeKey:
    return symbol_key("Class", name, path, line, 0)


def _func(name: str, path: str, line: int) -> NodeKey:
    return symbol_key("Function", name, path, line, 0)


def _node(key: NodeKey, label: str, **props: Any) -> UpsertNode:
    return UpsertNode(key, frozenset({label}), dict(props))


def _edge(kind: str, tag: str, start: NodeKey, end: NodeKey, **props: Any) -> UpsertEdge:
    return UpsertEdge((kind, tag), kind, start, end, dict(props))


def _enrich_view(root: Path) -> GraphView:
    """Post-seed graph carrying stale and foreign enrich edges."""
    apath = (root / "a.py").as_posix()
    bpath = (root / "b.py").as_posix()
    ppath = "/peer/x.py"
    cls_a = _cls("Alpha", apath, 1)
    cls_b = _cls("Beta", bpath, 3)
    func = _func("make", apath, 5)
    peer_cls = _cls("Peer", ppath, 1)
    peer_func = _func("pmake", ppath, 2)
    ext_base = ("ExternalClass", "Base")

    ops: list[Op] = [
        _node(cls_a, "Class", name="Alpha", path=apath, line_number=1),
        _node(cls_b, "Class", name="Beta", path=bpath, line_number=3),
        _node(func, "Function", name="make", path=apath, line_number=5),
        _node(peer_cls, "Class", name="Peer", path=ppath, line_number=1),
        _node(peer_func, "Function", name="pmake", path=ppath, line_number=2),
        _node(ext_base, "ExternalClass", name="Base"),
        # Stale scip-enrich edges the zero-row reconcile must remove.
        _edge("INSTANTIATES", "stale-i", func, cls_a, source="scip-enrich"),
        _edge("INHERITS", "stale-h1", cls_a, cls_b, source="scip-enrich"),
        _edge("INHERITS", "stale-h2", cls_a, ext_base, source="scip-enrich"),
        # Foreign-provenance edges survive the source-scoped delete.
        _edge("INSTANTIATES", "foreign-i", func, cls_a, source="ast-cpg"),
        _edge("INHERITS", "foreign-h", cls_a, cls_b, source="structure"),
        # Peer-root scip-enrich edges survive the root-scoped delete.
        _edge("INSTANTIATES", "peer-i", peer_func, peer_cls, source="scip-enrich"),
        _edge("INHERITS", "peer-h", peer_cls, cls_a, source="scip-enrich"),
    ]
    return GraphView.empty().apply(*ops)


def _edge_tuples(view: GraphView) -> set[tuple[object, ...]]:
    return {
        (e.type, e.start, e.end, tuple(sorted(e.props.items())))
        for e in view.edges().values()
    }


def test_enrich_stage_reconciles_with_zero_rows(tmp_path: Path) -> None:
    root = (tmp_path / "proj").resolve()
    root.mkdir()
    view = _enrich_view(root)

    result, _ = run_sequential(
        view,
        [EnrichInheritance()],
        StageContext(root=root, scip=_empty_index(root)),
    )

    remaining = _edge_tuples(result)
    apath, bpath = (root / "a.py").as_posix(), (root / "b.py").as_posix()
    cls_a, cls_b = _cls("Alpha", apath, 1), _cls("Beta", bpath, 3)
    func = _func("make", apath, 5)
    peer_cls, peer_func = _cls("Peer", "/peer/x.py", 1), _func(
        "pmake", "/peer/x.py", 2
    )

    def has_edge(kind: str, start: NodeKey, end: NodeKey, source: str) -> bool:
        return any(
            e[0] == kind and e[1] == start and e[2] == end and e[3] == (("source", source),)
            for e in remaining
        )

    # Every scip-enrich edge under the root is gone, including the
    # class -> ExternalClass family that shares the INHERITS delete.
    for gone in (
        ("INSTANTIATES", func, cls_a),
        ("INHERITS", cls_a, cls_b),
        ("INHERITS", cls_a, ("ExternalClass", "Base")),
    ):
        assert not has_edge(gone[0], gone[1], gone[2], "scip-enrich")
    # Foreign provenance and peer-root scip-enrich edges are preserved.
    assert has_edge("INSTANTIATES", func, cls_a, "ast-cpg")
    assert has_edge("INHERITS", cls_a, cls_b, "structure")
    assert has_edge("INSTANTIATES", peer_func, peer_cls, "scip-enrich")
    assert has_edge("INHERITS", peer_cls, cls_a, "scip-enrich")


def test_legacy_enrich_reconciles_with_zero_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The legacy writer must delete unconditionally like the stage."""
    root = (tmp_path / "proj").resolve()
    root.mkdir()
    view = _enrich_view(root)
    database = tmp_path / "enrich.rl"
    scip_path = tmp_path / "index.scip"
    write_index(scip_path, _empty_index(root))
    with RelateDriver.connect(database) as driver:
        publish.write_view(view, driver)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "enrich",
            "--root", str(root),
            "--scip", str(scip_path),
            "--write",
            "--db", str(database),
        ],
    )
    assert enrich_mod.main() == 0

    with RelateDriver.connect(database) as driver:
        legacy = publish.read_view(driver)

    # Stage and legacy agree on the reconciled graph.
    result, _ = run_sequential(
        view,
        [EnrichInheritance()],
        StageContext(root=root, scip=_empty_index(root)),
    )
    assert publish.normalize_view(result) == publish.normalize_view(legacy)


def test_package_of_top_level_module(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    assert package_of(root / "probe.py", root) == ""
    assert package_of(root / "pkg" / "mod.py", root) == "pkg"
    assert package_of(root / "pkg" / "__init__.py", root) == "pkg"
    assert package_of(root / "pkg" / "sub" / "mod.py", root) == "pkg.sub"


def test_top_level_relative_import_resolves_packageless() -> None:
    # ``from . import sibling`` in a top-level module names ``sibling`` —
    # the module is not its own package (previously resolved to
    # ``probe.sibling``, corroborating nothing).
    assert imported_modules("from . import sibling\n", "") == {"sibling"}
    assert imported_modules("from .sib import thing\n", "pkg") == {
        "pkg.sib",
        "pkg.sib.thing",
    }
    assert imported_modules("from ..sib import thing\n", "pkg.sub") == {
        "pkg.sib",
        "pkg.sib.thing",
    }


def test_stage_context_resolves_relative_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "proj").mkdir()
    context = StageContext(root=Path("proj"))
    assert context.root.is_absolute()
    assert context.root == (tmp_path / "proj").resolve()


def test_boundary_stage_reads_files_via_normalized_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative root reaches stages resolved, not REPO-joined."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "mod.py").write_text(
        "def f():\n    return g(1)\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    view, _ = run_sequential(
        GraphView.empty().apply(),
        [DeriveCallShapes()],
        StageContext(root=Path("proj")),
        available=SEED_ARTIFACTS | {"calls", "external", "external_scip"},
    )
    callshape_meta = view.meta["callshape"]
    assert isinstance(callshape_meta, dict)
    assert callshape_meta["rows"] > 0


def test_rebuild_normalizes_relative_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``rebuild`` accepts a cwd-relative root and resolves it once."""
    proj = tmp_path / "proj"
    shutil.copytree(FIXTURE, proj, ignore=shutil.ignore_patterns("__pycache__"))
    proj = proj.resolve()
    scip_path = tmp_path / "index.scip"
    write_index(scip_path, make_index(proj))
    script = tmp_path / "lsp.json"
    script.write_text("{}", encoding="utf-8")
    index = PyreflyScipDecoder().decode(scip_path, expected_root=proj)

    monkeypatch.chdir(tmp_path)

    def _lsp_factory() -> ScriptedLsp:
        return ScriptedLsp(script)

    view, times = pipeline.rebuild(
        Path("proj"),
        index,
        _lsp_factory,
    )

    prefix = proj.as_posix() + "/"
    functions = [
        n for n in view.nodes().values() if "Function" in n.labels
    ]
    assert functions
    assert all(str(n.props.get("path", "")).startswith(prefix) for n in functions)
    assert "verify" in times and "references" in times


def test_cli_build_accepts_relative_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``pipeline.main`` resolves a cwd-relative ``--root`` at entry."""
    proj = tmp_path / "proj"
    shutil.copytree(FIXTURE, proj, ignore=shutil.ignore_patterns("__pycache__"))
    proj = proj.resolve()
    scip_path = tmp_path / "index.scip"
    write_index(scip_path, make_index(proj))
    script = tmp_path / "lsp.json"
    script.write_text("{}", encoding="utf-8")
    target = tmp_path / "base.rl"

    monkeypatch.chdir(tmp_path)
    status = pipeline.main(
        [
            "--root", "proj",
            "--scip", str(scip_path),
            "--lsp-script", str(script),
            "--target", str(target),
        ],
        decoder=PyreflyScipDecoder(),
    )
    assert status == 0
    assert target.exists()


def test_stage_manifests_declare_graph_read_artifacts() -> None:
    """Audited needs: every artifact a stage's graph reads consume."""
    assert DeriveCallShapes.manifest.needs == frozenset(
        {"calls", "external", "external_scip"}
    )
    assert DeriveContext.manifest.needs == frozenset(
        {"seed", "chunks", "calls", "external", "spans", "external_scip"}
    )
    # ``structure`` can create ``ExternalClass`` candidates that cpg
    # resolves annotations against, so cpg must run after it.
    assert DeriveCpg.manifest.needs == frozenset(
        {"seed", "context", "enrich", "external", "stubresolve", "structure"}
    )
    assert DeriveStructure.manifest.needs == frozenset(
        {
            "seed",
            "scip_index",
            "spans",
            "enrich",
            "params",
            "external",
            "external_scip",
            "stubresolve",
        }
    )
    assert DeriveVerify.manifest.needs == frozenset(
        {
            "seed",
            "imports",
            "chunks",
            "calls",
            "external",
            "external_scip",
            "references",
            "cpg",
        }
    )
    # SCIP-consuming stages declare ``scip_index`` even though the index
    # arrives through the stage context rather than as a graph artifact —
    # the runner drops it from availability when ``context.scip`` is None.
    assert DeriveExternalScip.manifest.needs == frozenset({"seed", "scip_index"})
    assert DeriveStubResolve.manifest.needs == frozenset({"seed", "scip_index"})
    assert DeriveReferences.manifest.needs == frozenset(
        {"seed", "scip_index", "external", "external_scip", "stubresolve"}
    )


@pytest.mark.parametrize(
    "stage,available",
    [
        # Out-of-order verify: references/external_scip artifacts absent.
        (
            DeriveVerify(),
            SEED_ARTIFACTS
            | {"imports", "chunks", "calls", "external", "cpg"},
        ),
        # Out-of-order cpg: stubresolve's ``returns`` props absent.
        (
            DeriveCpg(),
            SEED_ARTIFACTS | {"context", "enrich", "external"},
        ),
    ],
)
def test_runner_rejects_missing_declared_inputs(
    stage: Stage, available: frozenset[str]
) -> None:
    """Missing declared inputs fail before the stage writes anything."""
    view = GraphView.empty().apply()
    with pytest.raises(ValueError, match="missing inputs"):
        run_sequential(
            view,
            [stage],
            StageContext(root=Path("/nonexistent")),
            available=available,
        )


SLICE15PKG = "slice15pkg"
EXT_FN = f"scip-python python {SLICE15PKG} 1.0 {SLICE15PKG}/ext_fn()."


def _stub_index(root: Path) -> ScipIndex:
    return ScipIndex(
        metadata=ScipMetadata(project_root=root.as_uri()),
        documents=(
            ScipDocument(
                relative_path="alpha.py",
                language="python",
                position_encoding=UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
                occurrences=(
                    ScipOccurrence(
                        symbol=EXT_FN, symbol_roles=0, range=(0, 4, 10)
                    ),
                ),
                symbols=(),
            ),
        ),
    )


def _stub_project(tmp_path: Path, name: str, layout: str) -> tuple[Path, Path]:
    """Project whose .venv site-packages uses ``layout`` (posix-style parts)."""
    root = (tmp_path / name / "proj").resolve()
    site = root / ".venv" / Path(*layout.split("/"))
    pkg = site / SLICE15PKG
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "def ext_fn(a):\n    return a\n", encoding="utf-8"
    )
    return root, site


@pytest.mark.parametrize(
    "layout",
    ["Lib/site-packages", "lib/python3.14/site-packages"],
)
def test_default_roots_finds_both_venv_layouts(
    tmp_path: Path, layout: str
) -> None:
    root, site = _stub_project(tmp_path, "proj", layout)
    candidates = default_roots(root)
    paths = [p for p, _scoped in candidates]
    assert site in paths
    # Resolution actually lands in the discovered directory.
    from cerberus_bench.reflex.helpers.stubresolve import candidate_files

    found = candidate_files(SLICE15PKG, SLICE15PKG, candidates)
    assert found and site in found[0].parents


def test_stub_path_portable_across_relocated_roots(tmp_path: Path) -> None:
    """Identical stubs under different venv layouts hash identically."""
    portable = []
    for name, layout in (
        ("win", "Lib/site-packages"),
        ("posix", "lib/python3.14/site-packages"),
    ):
        root, _site = _stub_project(tmp_path, name, layout)
        result, _ = run_sequential(
            GraphView.empty().apply(),
            [DeriveStubResolve()],
            StageContext(root=root, scip=_stub_index(root)),
        )
        portable.append(portable_normalized_view(result, root))
    assert portable[0] == portable[1]


def test_portable_normalized_view_scrubs_stub_roots(tmp_path: Path) -> None:
    key = ("ExternalFunction", "m.f")
    view = GraphView.empty().apply(
        UpsertNode(
            key,
            frozenset({"ExternalFunction"}),
            {
                "qualified_name": "m.f",
                "name": "f",
                "stub_path": "D:/x/proj/.venv/Lib/site-packages/m/__init__.pyi",
            },
        ),
        UpsertNode(
            ("ExternalClass", "C"),
            frozenset({"ExternalClass"}),
            {
                "name": "C",
                "stub_path": "D:/repo/typings/pyyaml/__init__.pyi",
            },
        ),
        UpsertNode(
            ("ExternalFunction", "t.g"),
            frozenset({"ExternalFunction"}),
            {
                "qualified_name": "t.g",
                "name": "g",
                "stub_path": "D:/x/typeshed/stdlib/t.pyi",
            },
        ),
    )
    text = json.dumps(portable_normalized_view(view, tmp_path))
    assert "<site-packages>/m/__init__.pyi" in text
    assert "<typings>/pyyaml/__init__.pyi" in text
    assert "<typeshed>/stdlib/t.pyi" in text
    assert "Lib/site-packages" not in text
    assert "/typings/" not in text.replace("<typings>", "")


def _pilot_enrich_view(root: Path) -> tuple[GraphView, NodeKey, NodeKey, NodeKey]:
    """Pilot fixture's ``Derived(Base)`` classes plus ``make_base`` caller.

    Returns ``(view, child_key, parent_key, func_key)`` where the class keys
    are the ones ``enrich_rows`` resolves for the ``gamma/Derived#`` ->
    ``beta/Base#`` ``is_implementation`` relationship.
    """
    gamma = (root / "gamma.py").as_posix()
    beta = (root / "beta.py").as_posix()
    child = _cls("Derived", gamma, 10)
    parent = _cls("Base", beta, 8)
    func = _func("make_base", gamma, 6)
    view = GraphView.empty().apply(
        _node(child, "Class", name="Derived", path=gamma, line_number=10),
        _node(parent, "Class", name="Base", path=beta, line_number=8),
        _node(func, "Function", name="make_base", path=gamma, line_number=6),
    )
    return view, child, parent, func


def _foreign_edge(kind: str, start: NodeKey, end: NodeKey) -> UpsertEdge:
    """Endpoint-keyed edge as a foreign writer would leave it in the view."""
    return UpsertEdge((kind, start, end), kind, start, end, {"source": "ast-cpg"})


def test_enrich_replacement_preserves_foreign_edge_provenance() -> None:
    """A replacement upsert must not retag another writer's same-endpoint edge."""
    root = FIXTURE.resolve()
    view, child, parent, func = _pilot_enrich_view(root)
    view = view.apply(
        _foreign_edge("INHERITS", child, parent),
        _foreign_edge("INSTANTIATES", func, parent),
    )
    index = make_index(root)

    result, _ = run_sequential(
        view,
        [EnrichInheritance()],
        StageContext(root=root, scip=index),
    )

    inherits = [
        e
        for e in result.edges().values()
        if e.type == "INHERITS" and e.start == child and e.end == parent
    ]
    instantiates = [
        e
        for e in result.edges().values()
        if e.type == "INSTANTIATES" and e.start == func and e.end == parent
    ]
    assert sorted(str(e.props.get("source")) for e in inherits) == [
        "ast-cpg",
        "scip-enrich",
    ]
    assert sorted(str(e.props.get("source")) for e in instantiates) == [
        "ast-cpg",
        "scip-enrich",
    ]


def test_legacy_enrich_replacement_preserves_foreign_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The legacy ``MERGE`` must scope to ``scip-enrich`` like the stage."""
    root = FIXTURE.resolve()
    view, child, parent, func = _pilot_enrich_view(root)
    view = view.apply(
        _foreign_edge("INHERITS", child, parent),
        _foreign_edge("INSTANTIATES", func, parent),
    )
    index = make_index(root)
    database = tmp_path / "enrich.rl"
    scip_path = tmp_path / "index.scip"
    write_index(scip_path, index)
    with RelateDriver.connect(database) as driver:
        publish.write_view(view, driver)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "enrich",
            "--root",
            str(root),
            "--scip",
            str(scip_path),
            "--write",
            "--db",
            str(database),
        ],
    )
    assert enrich_mod.main() == 0

    with RelateDriver.connect(database) as driver:
        legacy = publish.read_view(driver)

    inherits = [
        e
        for e in legacy.edges().values()
        if e.type == "INHERITS" and e.start == child and e.end == parent
    ]
    instantiates = [
        e
        for e in legacy.edges().values()
        if e.type == "INSTANTIATES" and e.start == func and e.end == parent
    ]
    assert sorted(str(e.props.get("source")) for e in inherits) == [
        "ast-cpg",
        "scip-enrich",
    ]
    assert sorted(str(e.props.get("source")) for e in instantiates) == [
        "ast-cpg",
        "scip-enrich",
    ]

    # Stage and legacy agree on the reconciled graph.
    result, _ = run_sequential(
        view,
        [EnrichInheritance()],
        StageContext(root=root, scip=index),
    )
    assert publish.normalize_view(result) == publish.normalize_view(legacy)


def test_runner_drops_scip_index_when_context_has_no_index(
    tmp_path: Path,
) -> None:
    """``scip_index`` availability follows ``context.scip``, not the default."""
    view = GraphView.empty().apply()
    root = tmp_path / "proj"
    with pytest.raises(ValueError, match="scip_index"):
        run_sequential(
            view,
            [DeriveExternalScip()],
            StageContext(root=root),
        )
    # With an index present the dependency check passes and the stage runs.
    result, _ = run_sequential(
        view,
        [DeriveExternalScip()],
        StageContext(root=root, scip=_empty_index(root)),
    )
    assert "external_scip" in result.meta


def test_portable_stub_scrub_scoped_to_stub_path(tmp_path: Path) -> None:
    """``/typings/`` in ordinary source paths stays distinct across files."""
    root = tmp_path / "checkout"
    root.mkdir()

    def view_for(prefix: str) -> GraphView:
        return GraphView.empty().apply(
            UpsertNode(
                ("File", f"{prefix}/typings/x.py"),
                frozenset({"File"}),
                {"path": f"{prefix}/typings/x.py"},
            ),
            UpsertNode(
                ("ExternalFunction", "m.f"),
                frozenset({"ExternalFunction"}),
                {
                    "qualified_name": "m.f",
                    "name": "f",
                    "stub_path": f"{prefix}/.venv/Lib/site-packages/m/__init__.pyi",
                },
            ),
        )

    first = portable_normalized_view(view_for("first"), root)
    second = portable_normalized_view(view_for("second"), root)
    # Ordinary paths remain distinct — only ``stub_path`` collapses.
    assert first != second
    text = json.dumps(first)
    assert "first/typings/x.py" in text
    assert "second/typings/x.py" not in text
    # The stub path still collapses to the stable placeholder.
    assert "<site-packages>/m/__init__.pyi" in text


def test_rebuild_lets_runner_own_batch_handoff() -> None:
    """``pipeline.rebuild`` declares batches; the runner accumulates
    artifact availability from stage manifests — including the parallel
    local batch — instead of reconstructing ``available`` by hand."""
    import inspect as _inspect

    source = _inspect.getsource(pipeline.rebuild)
    assert "run_batches" in source
    assert "local_artifacts" not in source
    assert "available=" not in source


class _MetaProbe(Stage):
    """Minimal stage that records whether it ran and emits one meta key."""

    def __init__(self, name: str, meta_key: str) -> None:
        self.manifest = StageManifest(
            name=name,
            needs=frozenset({"seed"}),
            produces=frozenset({name}),
            meta_keys=frozenset({meta_key}),
        )
        self.meta_key = meta_key
        self.ran = False

    @override
    def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
        self.ran = True
        return StageResult(meta={self.meta_key: {"ok": True}})


def test_run_batches_rejects_duplicate_meta_ownership_across_batches(
    tmp_path: Path,
) -> None:
    """One owner per run: a later batch cannot reuse an earlier meta key,
    and the rejection happens before any stage executes."""
    first = _MetaProbe("first", "shared.meta")
    second = _MetaProbe("second", "shared.meta")
    with pytest.raises(ValueError, match="duplicate metadata ownership"):
        run_batches(
            GraphView.empty().apply(),
            [[first], [second]],
            StageContext(root=tmp_path),
        )
    assert not first.ran
    assert not second.ran
