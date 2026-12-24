"""Graph-view pilot tests (tasks 1-4 of bench/tasks/todo.md).

Fixture: ``tests/fixtures/reflex_pilot/pilot_mod.py`` — a multiline function
with an external call (``json.dumps``), an in-repo call (``helper``), a
class with a method, and functions covering the empty/failed LSP paths.

The SCIP seed is hand-built but symbol-faithful: occurrence strings and
ranges match what ``pyrefly check --report-scip`` emits for the fixture
(verified against a live index), with ``project_root`` resolved at test
time so the index is portable across checkouts.

The reference path is the *existing* writer logic: the seed is published
to embedded Relate, then the production Cypher (``SPAN_UPDATE``,
``DELETE_LSP_EDGES``, ``UPSERT_EXTERNAL_NODES``, ``LSP_CALL_MERGE``) is
applied. The pilot path runs ``stage_spans``/``stage_external`` over a
``GraphView``. ``normalize_view``/``normalize_db`` reduce both to the same
canonical form for comparison.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import threading
from pathlib import Path
from typing import Any, Protocol

import pytest
import relate

from cerberus_bench.reflex import external as external_mod
from cerberus_bench.reflex import pilot, publish, spans as spans_mod
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.model.scip.index import (
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
)
from cerberus_bench.reflex.app.pipeline.seed import seed_view as _seed_view
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import Edge, NodeKey, external_key, symbol_key

FIXTURE = Path(__file__).parent / "fixtures" / "reflex_pilot"
SRC = FIXTURE / "pilot_mod.py"
MODULE = "scip-python python reflex-pilot-fixture 0.0.0 pilot_mod"
LSP_SOURCE = external_mod.LSP_CALL_SOURCE

# (name, symbol suffix, 0-based def line, col0, col1) — mirrors the real
# pyrefly SCIP output for this fixture.
DEFS = [
    ("helper", "helper().", 5, 4, 10),
    ("multiline", "multiline().", 9, 4, 13),
    ("plain", "plain().", 15, 4, 9),
    ("Greeter", "Greeter#", 19, 6, 13),
    ("greet", "Greeter#greet().", 20, 8, 13),
]


def make_index(root: Path) -> ScipIndex:
    occurrences = tuple(
        ScipOccurrence(
            symbol=f"{MODULE}/{suffix}",
            symbol_roles=1,
            range=(line0, col0, col1),
        )
        for _name, suffix, line0, col0, col1 in DEFS
    )
    return ScipIndex(
        metadata=ScipMetadata(project_root=root.as_uri()),
        documents=(
            ScipDocument(
                relative_path="pilot_mod.py",
                language="python",
                occurrences=occurrences,
            ),
        ),
    )


def seed_view() -> GraphView:
    return _seed_view(make_index(FIXTURE), FIXTURE)


def lsp_script(tmp_path: Path) -> Path:
    ext_uri = "file:///C:/Python314/Lib/json/__init__.py"
    no_calls: list[dict[str, object]] = []
    script: dict[str, Any] = {
        "functions": {
            # helper: lookup succeeds, no outgoing calls — clears prior edges.
            f"{SRC}:6": {
                "prepare": [{"name": "helper"}],
                "calls": {"helper": no_calls},
            },
            # multiline: one external call, one in-repo call (filtered).
            f"{SRC}:10": {
                "prepare": [{"name": "multiline"}],
                "calls": {
                    "multiline": [
                        {
                            "to": {
                                "uri": ext_uri,
                                "name": "dumps",
                                "detail": "json.dumps",
                            },
                            "fromRanges": [
                                {"start": {"line": 11, "character": 19}}
                            ],
                        },
                        {
                            "to": {
                                "uri": SRC.as_uri(),
                                "name": "helper",
                            },
                            "fromRanges": [
                                {"start": {"line": 10, "character": 11}}
                            ],
                        },
                    ]
                },
            },
            # plain: the lookup fails — incomplete evidence, edges preserved.
            f"{SRC}:16": {"error": "lsp exploded"},
            # greet: no script entry — default successful empty response.
        }
    }
    path = tmp_path / "lsp.json"
    path.write_text(json.dumps(script), encoding="utf-8")
    return path


def ctx_for(script_path: Path) -> pilot.Ctx:
    def _lsp_factory() -> ScriptedLsp:
        return ScriptedLsp(script_path)

    return pilot.Ctx(
        root=FIXTURE,
        lsp_factory=_lsp_factory,
    )


def function_key(view: GraphView, name: str) -> NodeKey:
    for key, node in view.nodes().items():
        if "Function" in node.labels and node.props.get("name") == name:
            return key
    raise AssertionError(f"no Function node named {name}")


def preseed_legacy_edges(view: GraphView) -> GraphView:
    """Pre-existing LSP edges: helper's must be cleared (queried, empty),
    plain's must survive (lookup failed)."""
    ops: list[UpsertNode | UpsertEdge] = []
    for name, qn in (("helper", "legacy.helper"), ("plain", "legacy.plain")):
        start = function_key(view, name)
        end = external_key(qn)
        ops.append(
            UpsertNode(
                end,
                frozenset({"ExternalFunction"}),
                {
                    "qualified_name": qn,
                    "name": qn,
                    "uri": "file:///legacy",
                    "module": qn,
                    "lang": "python",
                },
            )
        )
        ops.append(
            UpsertEdge(
                pilot.calls_external_key(start, end, 7, 4, LSP_SOURCE),
                "CALLS_EXTERNAL",
                start,
                end,
                {"line_number": 7, "call_col": 4, "source": LSP_SOURCE},
            )
        )
    return view.apply(*ops)


def function_rows(view: GraphView) -> list[dict[str, object]]:
    return pilot._function_rows(view, FIXTURE)


def apply_harvest_relate(db: Any, result: external_mod.Harvest) -> None:
    """The reference write path: production Cypher on embedded Relate."""
    db.execute(external_mod.DELETE_LSP_EDGES, {"rows": result.queried}).consume()
    if result.external:
        db.execute(
            external_mod.UPSERT_EXTERNAL_NODES,
            {"rows": list(result.external.values())},
        ).consume()
    if result.edges:
        db.execute(external_mod.LSP_CALL_MERGE, {"rows": result.edges}).consume()


def reference_graph(
    view: GraphView, script_path: Path, target: Path
) -> tuple[object, external_mod.Harvest]:
    """Seed -> legacy spans Cypher -> legacy external writes on Relate."""
    publish.publish_view(view, target)
    db = relate.connect(str(target))
    db.execute(spans_mod.SPAN_UPDATE, {"rows": spans_mod.span_rows(FIXTURE)}).consume()
    lsp = ScriptedLsp(script_path)
    result = external_mod.harvest(lsp, function_rows(view), FIXTURE)
    apply_harvest_relate(db, result)
    norm = publish.normalize_db(db)
    db.close()
    return norm, result


# --- task 1: repeatable reference -------------------------------------------


def test_reference_and_pilot_produce_identical_graphs(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = preseed_legacy_edges(seed_view())

    ref_norm, harvest_result = reference_graph(
        view, script, tmp_path / "ref.rl"
    )
    out, _ = pilot.run_sequential(view, ["spans", "external"], ctx_for(script))
    pilot_norm = publish.normalize_view(out)

    assert pilot_norm == ref_norm

    # Sanity on what the graph actually contains.
    nodes, edges = out.materialize()
    ext_nodes = [n for n in nodes.values() if "ExternalFunction" in n.labels]
    assert {str(n.props.get("qualified_name")) for n in ext_nodes} == {
        "legacy.helper",
        "legacy.plain",
        "json.dumps",
    }
    lsp_edges = [e for e in edges.values() if e.type == "CALLS_EXTERNAL"]
    # helper's legacy edge cleared (queried + empty), plain's preserved
    # (failed lookup), multiline -> json.dumps added.
    assert len(lsp_edges) == 2


def test_replay_is_deterministic(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = preseed_legacy_edges(seed_view())
    ctx = ctx_for(script)
    a, _ = pilot.run_sequential(view, ["spans", "external"], ctx)
    b, _ = pilot.run_sequential(view, ["spans", "external"], ctx)
    assert publish.normalize_view(a) == publish.normalize_view(b)


def test_empty_response_clears_and_failure_preserves(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = preseed_legacy_edges(seed_view())
    out, _ = pilot.run_sequential(view, ["spans", "external"], ctx_for(script))

    survivors = {
        (e.start, e.end)
        for e in out.edges().values()
        if e.type == "CALLS_EXTERNAL"
    }
    helper_key = function_key(view, "helper")
    plain_key = function_key(view, "plain")
    # helper was queried with zero outgoing calls: its lsp edge is gone.
    assert not any(s == helper_key for s, _ in survivors)
    # plain's lookup raised: its edge is untouched incomplete evidence.
    assert any(s == plain_key for s, _ in survivors)
    # The failure is exposed, not silent.
    ext_meta = out.meta["external"]
    assert isinstance(ext_meta, dict)
    assert ext_meta["failed"] == 1
    assert ext_meta["failed_funcs"] == [
        {"path": SRC.as_posix(), "line": 16}
    ]


# --- task 2: stage contract ---------------------------------------------------


def test_stages_leave_input_view_untouched(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = seed_view()
    before = publish.normalize_view(view)
    ctx = ctx_for(script)
    out = pilot.stage_spans(view, ctx)
    assert publish.normalize_view(view) == before
    out2 = pilot.stage_external(out, ctx)
    assert publish.normalize_view(out) != publish.normalize_view(out2)
    # The intermediate view still equals its own earlier state.
    assert publish.normalize_view(view) == before


def test_stages_require_no_database(tmp_path: Path) -> None:
    # Captured LSP data applies with no neo4j/relate connection at all.
    script = lsp_script(tmp_path)
    out, _ = pilot.run_sequential(
        seed_view(), ["spans", "external"], ctx_for(script)
    )
    ext_meta = out.meta["external"]
    assert isinstance(ext_meta, dict)
    assert ext_meta["symbols"] == 1


# --- task 3: parallel batch ----------------------------------------------------


def test_parallel_batch_equals_sequential(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = seed_view()
    seq, _ = pilot.run_sequential(view, ["spans", "external"], ctx_for(script))
    par, _ = pilot.run_batch(view, ["spans", "external"], ctx_for(script))
    assert publish.normalize_view(par) == publish.normalize_view(seq)


def test_batch_order_independent_under_sync(tmp_path: Path) -> None:
    """Force both completion orders; declared order still decides compose."""
    script = lsp_script(tmp_path)
    view = seed_view()
    ctx = ctx_for(script)
    seq, _ = pilot.run_sequential(view, ["spans", "external"], ctx_for(script))
    seq_norm = publish.normalize_view(seq)

    orig = dict(pilot.STAGES)

    class _StageFn(Protocol):
        def __call__(self, view: GraphView, ctx: pilot.Ctx) -> GraphView: ...

    def run_with_order(first: str) -> GraphView:
        """Hold ``second`` until ``first`` has fully completed."""
        second = "external" if first == "spans" else "spans"
        gate = {n: threading.Event() for n in ("spans", "external")}
        done = {n: threading.Event() for n in ("spans", "external")}

        def wrap(name: str) -> _StageFn:
            def stage(view: GraphView, ctx: pilot.Ctx) -> GraphView:
                gate[name].wait(timeout=10)
                out = orig[name](view, ctx)
                done[name].set()
                return out

            return stage

        try:
            for name in ("spans", "external"):
                pilot.STAGES[name] = wrap(name)
            result: dict[str, GraphView] = {}

            def go() -> None:
                result["out"], _ = pilot.run_batch(
                    view, ["spans", "external"], ctx
                )

            th = threading.Thread(target=go)
            th.start()
            # Let ``first`` run to completion while ``second`` is held.
            gate[first].set()
            assert done[first].wait(timeout=10)
            gate[second].set()
            th.join(timeout=10)
            assert not th.is_alive()
            return result["out"]
        finally:
            for name, stage in orig.items():
                pilot.STAGES[name] = stage

    for first in ("external", "spans"):
        out = run_with_order(first)
        assert publish.normalize_view(out) == seq_norm


def test_batch_rejects_missing_input_and_conflicts(tmp_path: Path) -> None:
    view = seed_view()

    def _identity(v: GraphView, _c: pilot.Ctx) -> GraphView:
        return v

    # Intra-batch dependency: a stage needing another member's output.
    pilot.MANIFESTS["dep"] = pilot.Manifest(
        name="dep",
        needs=frozenset({"spans"}),
        produces=frozenset({"dep"}),
        writes=frozenset({("node", "DepNode")}),
    )
    try:
        with pytest.raises(ValueError, match="in-batch"):
            pilot.validate_batch(
                [("dep", _identity), ("spans", pilot.stage_spans)],
                pilot.SEED_ARTIFACTS | {"spans"},
            )
        # Write conflict: two stages owning CALLS_EXTERNAL.
        pilot.MANIFESTS["ext2"] = pilot.Manifest(
            name="ext2",
            needs=frozenset({"seed"}),
            produces=frozenset({"ext2"}),
            writes=frozenset({("edge", "CALLS_EXTERNAL")}),
        )
        with pytest.raises(ValueError, match="conflict"):
            pilot.validate_batch(
                [("external", pilot.stage_external), ("ext2", _identity)],
                pilot.SEED_ARTIFACTS,
            )
    finally:
        pilot.MANIFESTS.pop("dep", None)
        pilot.MANIFESTS.pop("ext2", None)


def test_batch_failure_propagates_and_nothing_applies(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = seed_view()
    before = publish.normalize_view(view)

    def boom(view: GraphView, ctx: pilot.Ctx) -> GraphView:
        raise RuntimeError("stage exploded")

    orig = pilot.STAGES["spans"]
    pilot.STAGES["spans"] = boom
    try:
        with pytest.raises(RuntimeError, match="stage exploded"):
            pilot.run_batch(view, ["spans", "external"], ctx_for(script))
    finally:
        pilot.STAGES["spans"] = orig
    # Input untouched; no partial composition escaped.
    assert publish.normalize_view(view) == before


# --- task 4: verify + publish -------------------------------------------------


def test_verify_pilot_accepts_good_graph(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    out, _ = pilot.run_sequential(
        seed_view(), ["spans", "external"], ctx_for(script)
    )
    report = pilot.verify_pilot(out, FIXTURE)
    assert report.ok, report.summary()


def test_verify_pilot_flags_bad_spans(tmp_path: Path) -> None:
    view = seed_view()  # SCIP seed: end_line == line_number, spans never ran
    report = pilot.verify_pilot(view, FIXTURE)
    # Seed end_line equals line_number (>= holds), so spans check passes;
    # break it explicitly to see the check fire.
    nodes = view.nodes()
    key = function_key(view, "helper")
    node = nodes[key]
    bad = view.apply(
        __import__("cerberus_bench.reflex.model.graph.changes", fromlist=["SetProp"]).SetProp(
            key, "end_line", 0
        )
    )
    report = pilot.verify_pilot(bad, FIXTURE)
    assert not report.ok
    assert any(c.name == "function_spans" and not c.ok for c in report.checks)


def test_publish_then_query_roundtrip(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    out, _ = pilot.run_sequential(
        seed_view(), ["spans", "external"], ctx_for(script)
    )
    target = tmp_path / "pilot.rl"
    publish.publish_view(out, target)
    assert target.exists()

    db = relate.connect(str(target))
    try:
        assert publish.normalize_db(db) == publish.normalize_view(out)
        counts = {
            r["label"]: r["n"]
            for r in db.execute(
                "MATCH (n) UNWIND labels(n) AS l RETURN l AS label, count(*) AS n"
            )
        }
        assert counts.get("Function") == 4
        assert counts.get("Class") == 1
        assert counts.get("ExternalFunction") == 1
        edges = list(
            db.execute(
                "MATCH ()-[r:CALLS_EXTERNAL]->() RETURN r.source AS s"
            )
        )
        assert len(edges) == 1
    finally:
        db.close()


def test_publish_failure_leaves_no_partial_graph(tmp_path: Path) -> None:
    # An edge whose endpoint was never created must fail before publish.
    view = seed_view()
    ghost = external_key("ghost.missing")
    start = function_key(view, "helper")
    broken = view.apply(
        UpsertEdge(
            ("CALLS_EXTERNAL", start, ghost, 1, 0, LSP_SOURCE),
            "CALLS_EXTERNAL",
            start,
            ghost,
            {"line_number": 1, "source": LSP_SOURCE},
        )
    )
    target = tmp_path / "broken.rl"
    with pytest.raises(ValueError, match="missing node"):
        publish.publish_view(broken, target)
    assert not target.exists()
    assert not (tmp_path / "broken.rl.tmp.rl").exists()
