"""Local-graph slice tests: calls / enrich / imports / params as view stages.

Fixture ``tests/fixtures/reflex_pilot_local`` has three modules: ``alpha``
and ``gamma`` import ``beta``; ``alpha`` calls ``helper``/``beta.helper``/
``caller_one``; ``gamma`` instantiates ``beta.Base``; ``beta.Base`` inherits
``builtins.ValueError``. The hand-built SCIP index transcribes pyrefly's real
output for this fixture verbatim (occurrences, symbols, and the
``is_implementation`` relationship captured from ``scipgen``), including the
role-0 references the ``calls``/``enrich`` stages consume;
``project_root`` is resolved at test time so the index stays portable.

The reference path applies the production Cypher (``SPAN_UPDATE``,
``CALLS_DELETE``/``CALLS_MERGE``, ``IMPORTS_DELETE_*``/``IMPORTS_MERGE``,
``PARAMS_UPDATE``, ``INSTANTIATES_*``/``INHERITS_*``/``EXTERNAL_BASES_MERGE``)
to embedded Relate; the pilot path runs the view stages.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import relate

from cerberus_bench.reflex import calls as calls_mod
from cerberus_bench.reflex import enrich as enrich_mod
from cerberus_bench.reflex import imports as imports_mod
from cerberus_bench.reflex import params as params_mod
from cerberus_bench.reflex import publish, spans as spans_mod
from cerberus_bench.reflex.app.pipeline.runner import run_parallel, run_sequential
from cerberus_bench.reflex.app.pipeline.seed import seed_view
from cerberus_bench.reflex.app.pipeline.stages import (
    DeriveSpans,
    EnrichInheritance,
    ExtractParams,
    InferCallEdges,
    ResolveExternalCalls,
    ResolveImports,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.model.graph.records import prop_int, prop_str
from cerberus_bench.reflex.model.pipeline.stage import StageContext
from cerberus_bench.reflex.model.scip.index import (
    UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
    ScipRelationship,
    ScipSymbolInfo,
)
from cerberus_bench.reflex.app.pipeline.seed import seed_view
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView

FIXTURE = Path(__file__).parent / "fixtures" / "reflex_pilot_local"
P = "scip-python python . . "
VALUE_ERROR = "scip-python python python-stdlib 3.14 builtins/ValueError#"

# (symbol_roles, symbol, [line0, col0, col1]) — verbatim pyrefly SCIP output.
ALPHA_OCCS = [
    (1, f"{P}alpha/__init__:", [0, 0, 0]),
    (1, f"{P}alpha/caller_one().", [6, 4, 14]),
    (1, f"{P}alpha/caller_one().(x)", [6, 15, 16]),
    (1, f"{P}alpha/caller_two().", [10, 4, 14]),
    (0, f"{P}beta/__init__:", [2, 7, 11]),
    (0, f"{P}beta/__init__:", [3, 5, 9]),
    (0, f"{P}beta/helper().", [3, 17, 23]),
    (0, f"{P}beta/helper().", [7, 11, 17]),
    (0, f"{P}alpha/caller_one().(x)", [7, 18, 19]),
    (0, f"{P}beta/__init__:", [7, 23, 27]),
    (0, f"{P}beta/helper().", [7, 28, 34]),
    (0, f"{P}alpha/caller_one().(x)", [7, 35, 36]),
    (0, f"{P}alpha/caller_one().", [11, 11, 21]),
    (1, f"{P}alpha/describe_helper().", [14, 4, 19]),
    (0, f"{P}beta/helper().", [15, 11, 17]),
]
BETA_OCCS = [
    (1, f"{P}beta/__init__:", [0, 0, 0]),
    (1, f"{P}beta/helper().", [3, 4, 10]),
    (1, f"{P}beta/helper().(x)", [3, 11, 12]),
    (1, f"{P}beta/Base#", [7, 6, 10]),
    (0, f"{P}beta/helper().(x)", [4, 11, 12]),
    (0, VALUE_ERROR, [7, 11, 21]),
]
GAMMA_OCCS = [
    (1, f"{P}gamma/__init__:", [0, 0, 0]),
    (1, f"{P}gamma/make_base().", [5, 4, 13]),
    (0, f"{P}beta/__init__:", [2, 5, 9]),
    (0, f"{P}beta/Base#", [2, 17, 21]),
    (0, f"{P}beta/Base#", [6, 11, 15]),
    (1, f"{P}gamma/Derived#", [9, 6, 13]),
    (0, f"{P}beta/Base#", [9, 14, 18]),
    (1, f"{P}gamma/error_type().", [13, 4, 14]),
    (0, VALUE_ERROR, [14, 11, 21]),
]

# (symbol, [(target_symbol, is_implementation), ...]) per document.
SymSpec = tuple[str, list[tuple[str, bool]]]
ALPHA_SYMS: list[SymSpec] = [
    (f"{P}alpha/__init__:", []),
    (f"{P}alpha/caller_one().", []),
    (f"{P}alpha/caller_one().(x)", []),
    (f"{P}alpha/caller_two().", []),
    (f"{P}alpha/describe_helper().", []),
]
BETA_SYMS: list[SymSpec] = [
    (f"{P}beta/__init__:", []),
    (f"{P}beta/helper().", []),
    (f"{P}beta/helper().(x)", []),
    (f"{P}beta/Base#", [(VALUE_ERROR, True)]),
]
GAMMA_SYMS: list[SymSpec] = [
    (f"{P}gamma/__init__:", []),
    (f"{P}gamma/make_base().", []),
    (f"{P}gamma/Derived#", [(f"{P}beta/Base#", True)]),
    (f"{P}gamma/error_type().", []),
]


def make_index(root: Path) -> ScipIndex:
    documents = []
    for rel, occs, syms in (
        ("alpha.py", ALPHA_OCCS, ALPHA_SYMS),
        ("beta.py", BETA_OCCS, BETA_SYMS),
        ("gamma.py", GAMMA_OCCS, GAMMA_SYMS),
    ):
        occurrences = tuple(
            ScipOccurrence(
                symbol=symbol,
                symbol_roles=roles,
                range=tuple(rng),
            )
            for roles, symbol, rng in occs
        )
        symbols = tuple(
            ScipSymbolInfo(
                symbol=sym,
                relationships=tuple(
                    ScipRelationship(
                        symbol=target, is_implementation=is_impl
                    )
                    for target, is_impl in rels
                ),
            )
            for sym, rels in syms
        )
        documents.append(
            ScipDocument(
                relative_path=rel,
                language="python",
                position_encoding=UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
                occurrences=occurrences,
                symbols=symbols,
            )
        )
    return ScipIndex(
        metadata=ScipMetadata(project_root=root.as_uri()),
        documents=tuple(documents),
    )


def seed_and_index() -> tuple[GraphView, ScipIndex]:
    index = make_index(FIXTURE)
    return seed_view(index, FIXTURE), index


def _chunks(rows: list[dict[str, Any]], n: int = 1000):
    for i in range(0, len(rows), n):
        yield rows[i : i + n]


def reference_graph(
    view: GraphView, index: ScipIndex, target: Path
):
    """Seed -> legacy spans/calls/enrich/imports/params writes on Relate."""
    publish.publish_view(view, target)
    db = relate.connect(str(target))
    root_prefix = FIXTURE.as_posix() + "/"
    db.execute(
        spans_mod.SPAN_UPDATE, {"rows": spans_mod.span_rows(FIXTURE)}
    ).consume()

    rows, _ = calls_mod.call_rows(index, FIXTURE)
    db.execute(calls_mod.CALLS_DELETE, {"root": root_prefix}).consume()
    for chunk in _chunks(rows):
        db.execute(calls_mod.CALLS_MERGE, {"rows": chunk}).consume()

    classes = {
        (r["path"], r["line"])
        for r in db.execute(
            "MATCH (k:Class) WHERE k.path STARTS WITH $prefix "
            "RETURN k.path AS path, k.line_number AS line",
            {"prefix": root_prefix},
        )
    }
    irows, inherits, ext = enrich_mod.enrich_rows(index, FIXTURE, classes)
    # Deletes run unconditionally under --write (slice 15), merges only
    # when there are replacement rows.
    db.execute(
        enrich_mod.INSTANTIATES_DELETE, {"root": root_prefix}
    ).consume()
    db.execute(enrich_mod.INHERITS_DELETE, {"root": root_prefix}).consume()
    if irows:
        db.execute(enrich_mod.INSTANTIATES_MERGE, {"rows": irows}).consume()
    if inherits:
        db.execute(enrich_mod.INHERITS_MERGE, {"rows": inherits}).consume()
    if ext:
        db.execute(enrich_mod.EXTERNAL_BASES_MERGE, {"rows": ext}).consume()

    skip = {".venv", "__pycache__", "_build", "data"}
    files = [
        p
        for p in FIXTURE.rglob("*.py")
        if not any(part in skip for part in p.parts)
    ]
    imps = imports_mod.find_import_edges(FIXTURE, files)
    db.execute(imports_mod.IMPORTS_DELETE_SCIP, {"root": root_prefix}).consume()
    db.execute(imports_mod.IMPORTS_DELETE_AST, {"root": root_prefix}).consume()
    db.execute(imports_mod.IMPORTS_MERGE, {"rows": imps}).consume()

    prows = params_mod.rows_for(FIXTURE)
    for chunk in _chunks(prows):
        db.execute(params_mod.PARAMS_UPDATE, {"rows": chunk}).consume()

    norm = publish.normalize_db(db)
    db.close()
    return norm


def stage_context(index: ScipIndex) -> StageContext:
    return StageContext(root=FIXTURE, scip=index)


def _local_stages() -> list[DeriveSpans | InferCallEdges | EnrichInheritance | ResolveImports | ExtractParams]:
    return [
        DeriveSpans(),
        InferCallEdges(),
        EnrichInheritance(),
        ResolveImports(),
        ExtractParams(),
    ]


def test_local_stages_match_reference(tmp_path: Path) -> None:
    view, index = seed_and_index()
    ref = reference_graph(view, index, tmp_path / "ref.rl")
    out, _ = run_sequential(view, _local_stages(), stage_context(index))
    assert publish.normalize_view(out) == ref


def test_local_batch_parallel_matches_sequential(tmp_path: Path) -> None:
    view, index = seed_and_index()
    seq, _ = run_sequential(view, _local_stages(), stage_context(index))
    # external joins the batch with an empty replay: every lookup succeeds
    # with zero outgoing calls, exercising a sixth disjoint writer.
    script = tmp_path / "empty.json"
    script.write_text('{"functions": {}}', encoding="utf-8")
    ext = ResolveExternalCalls(lsp_factory=lambda: ScriptedLsp(script))
    par, _ = run_parallel(view, [*_local_stages(), ext], stage_context(index))
    seq_with_ext, _ = run_sequential(
        view, [*_local_stages(), ext], stage_context(index)
    )
    assert publish.normalize_view(par) == publish.normalize_view(seq_with_ext)


def test_calls_edges_and_provenance() -> None:
    view, index = seed_and_index()
    out, _ = run_sequential(view, _local_stages(), stage_context(index))

    calls = [e for e in out.edges().values() if e.type == "CALLS"]
    assert len(calls) == 3
    # Every CALLS edge carries the writer's provenance triple.
    for e in calls:
        assert e.props["source"] == "pyrefly-scip+ast"
        assert e.props["confidence_label"] == "EXTRACTED"
        assert e.props["resolution_tier"] == 1
    lines = sorted((e.props["line_number"], e.props["call_col"]) for e in calls)
    assert lines == [(8, 11), (8, 28), (12, 11)]


def test_enrich_edges_and_external_class() -> None:
    view, index = seed_and_index()
    out, _ = run_sequential(view, _local_stages(), stage_context(index))
    nodes, edges = out.materialize()

    inst = [e for e in edges.values() if e.type == "INSTANTIATES"]
    assert len(inst) == 1
    assert inst[0].props == {"source": "scip-enrich"}
    caller = nodes[inst[0].start]
    assert caller.props["name"] == "make_base"
    assert prop_str(caller, "path").endswith("gamma.py")
    assert nodes[inst[0].end].props["name"] == "Base"

    inherits = [e for e in edges.values() if e.type == "INHERITS"]
    assert len(inherits) == 2
    assert all(edge.props == {"source": "scip-enrich"} for edge in inherits)
    external = next(
        edge for edge in inherits if "ExternalClass" in nodes[edge.end].labels
    )
    assert nodes[external.start].props["name"] == "Base"
    ext = nodes[external.end]
    assert ext.props == {"name": "ValueError"}
    internal = next(
        edge for edge in inherits if "ExternalClass" not in nodes[edge.end].labels
    )
    assert nodes[internal.start].props["name"] == "Derived"
    assert nodes[internal.end].props["name"] == "Base"


def test_imports_and_params_facts() -> None:
    view, index = seed_and_index()
    out, _ = run_sequential(view, _local_stages(), stage_context(index))

    imports = [e for e in out.edges().values() if e.type == "IMPORTS"]
    assert len(imports) == 2
    assert {e.props["source"] for e in imports} == {"ast-imports"}
    pairs = set()
    nodes = out.nodes()
    for e in imports:
        pairs.add(
            (
                prop_str(nodes[e.start], "path").rsplit("/", 1)[-1],
                prop_str(nodes[e.end], "path").rsplit("/", 1)[-1],
            )
        )
    assert pairs == {("alpha.py", "beta.py"), ("gamma.py", "beta.py")}

    funcs = {
        (prop_str(n, "path").rsplit("/", 1)[-1], prop_int(n, "line_number")): n
        for n in nodes.values()
        if "Function" in n.labels
    }
    helper = funcs[("beta.py", 4)]
    assert helper.props["params"] == ["x"]
    assert helper.props["arity"] == 1
    caller_one = funcs[("alpha.py", 7)]
    assert caller_one.props["params"] == ["x"]
    caller_two = funcs[("alpha.py", 11)]
    assert caller_two.props["params"] == []
    assert caller_two.props["arity"] == 0
    make_base = funcs[("gamma.py", 6)]
    assert make_base.props["params"] == []
    # sig_spec is the lossless JSON form consumed by arityaudit.
    assert '"kind": "pos_or_kw"' in prop_str(caller_one, "sig_spec")


def test_calls_stage_requires_scip() -> None:
    import pytest

    view, _index = seed_and_index()
    with pytest.raises(ValueError, match="scip_index"):
        run_sequential(view, [InferCallEdges()], StageContext(root=FIXTURE))


def test_enrich_stage_requires_scip() -> None:
    import pytest

    view, _index = seed_and_index()
    with pytest.raises(ValueError, match="scip_index"):
        run_sequential(view, [EnrichInheritance()], StageContext(root=FIXTURE))
