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

import json
import threading
from pathlib import Path
from typing import Any, override

import pytest
import relate

from cerberus_bench.reflex import external as external_mod
from cerberus_bench.reflex import publish, spans as spans_mod
from cerberus_bench.reflex.app.pipeline import runner as app_runner
from cerberus_bench.reflex.app.pipeline.seed import seed_view as _seed_view
from cerberus_bench.reflex.app.pipeline.stages import (
    DeriveSpans,
    ResolveExternalCalls,
)
from cerberus_bench.reflex.app.pipeline.stages._support import (
    calls_external_key,
    function_rows as _function_rows,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.model.graph.changes import SetProp, UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import (
    Edge,
    NodeKey,
    external_key,
    prop_int,
    symbol_key,
)
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.model.scip.index import (
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
)
from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol, Stage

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


def _stages_for(script_path: Path) -> list[Stage]:
    def _lsp_factory() -> ScriptedLsp:
        return ScriptedLsp(script_path)

    return [DeriveSpans(), ResolveExternalCalls(lsp_factory=_lsp_factory)]


def ctx_for() -> StageContext:
    return StageContext(root=FIXTURE)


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
                calls_external_key(start, end, 7, 4, LSP_SOURCE),
                "CALLS_EXTERNAL",
                start,
                end,
                {"line_number": 7, "call_col": 4, "source": LSP_SOURCE},
            )
        )
    return view.apply(*ops)


def function_rows(view: GraphView) -> list[dict[str, object]]:
    return _function_rows(view, FIXTURE)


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
    out, _ = app_runner.run_sequential(view, _stages_for(script), ctx_for())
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
    ctx = ctx_for()
    stages = _stages_for(script)
    a, _ = app_runner.run_sequential(view, stages, ctx)
    b, _ = app_runner.run_sequential(view, stages, ctx)
    assert publish.normalize_view(a) == publish.normalize_view(b)


def test_empty_response_clears_and_failure_preserves(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = preseed_legacy_edges(seed_view())
    out, _ = app_runner.run_sequential(view, _stages_for(script), ctx_for())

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
    ctx = ctx_for()
    spans_stage, external_stage = _stages_for(script)
    out = app_runner.apply_result(view, spans_stage, spans_stage.run(view, ctx))
    assert publish.normalize_view(view) == before
    out2 = app_runner.apply_result(out, external_stage, external_stage.run(out, ctx))
    assert publish.normalize_view(out) != publish.normalize_view(out2)
    # The intermediate view still equals its own earlier state.
    assert publish.normalize_view(view) == before


def test_stages_require_no_database(tmp_path: Path) -> None:
    # Captured LSP data applies with no neo4j/relate connection at all.
    script = lsp_script(tmp_path)
    out, _ = app_runner.run_sequential(seed_view(), _stages_for(script), ctx_for())
    ext_meta = out.meta["external"]
    assert isinstance(ext_meta, dict)
    assert ext_meta["symbols"] == 1


# --- task 3: parallel batch ----------------------------------------------------


def test_parallel_batch_equals_sequential(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = seed_view()
    seq, _ = app_runner.run_sequential(view, _stages_for(script), ctx_for())
    par, _ = app_runner.run_parallel(view, _stages_for(script), ctx_for())
    assert publish.normalize_view(par) == publish.normalize_view(seq)


def test_batch_order_independent_under_sync(tmp_path: Path) -> None:
    """Force both completion orders; declared order still decides compose."""
    script = lsp_script(tmp_path)
    view = seed_view()
    ctx = ctx_for()
    spans_stage, external_stage = _stages_for(script)
    seq, _ = app_runner.run_sequential(view, [spans_stage, external_stage], ctx)
    seq_norm = publish.normalize_view(seq)

    def run_with_order(first: str) -> GraphView:
        """Hold ``second`` until ``first`` has fully completed."""
        second = "external" if first == "spans" else "spans"
        gate = {n: threading.Event() for n in ("spans", "external")}
        done = {n: threading.Event() for n in ("spans", "external")}

        class _GatedStage(Stage):
            def __init__(self, name: str, inner: Stage) -> None:
                self._name = name
                self._inner = inner
                self.manifest = inner.manifest

            @override
            def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
                gate[self._name].wait(timeout=10)
                res = self._inner.run(graph, context)
                done[self._name].set()
                return res

        stages: list[Stage] = [
            _GatedStage("spans", spans_stage),
            _GatedStage("external", external_stage),
        ]
        result: dict[str, GraphView] = {}

        def go() -> None:
            result["out"], _ = app_runner.run_parallel(view, stages, ctx)

        th = threading.Thread(target=go)
        th.start()
        # Let ``first`` run to completion while ``second`` is held.
        gate[first].set()
        assert done[first].wait(timeout=10)
        gate[second].set()
        th.join(timeout=10)
        assert not th.is_alive()
        return result["out"]

    for first in ("external", "spans"):
        out = run_with_order(first)
        assert publish.normalize_view(out) == seq_norm


def test_batch_rejects_missing_input_and_conflicts(tmp_path: Path) -> None:
    # Intra-batch dependency: a stage needing another member's output.
    dep = StageManifest(
        name="dep",
        needs=frozenset({"spans"}),
        produces=frozenset({"dep"}),
        writes=frozenset({WriteClaim.for_node("DepNode")}),
    )
    with pytest.raises(ValueError, match="in-batch"):
        app_runner.validate_parallel_manifests(
            [dep, DeriveSpans().manifest],
            app_runner.SEED_ARTIFACTS | {"spans"},
        )
    # Write conflict: two stages owning CALLS_EXTERNAL.
    ext2 = StageManifest(
        name="ext2",
        needs=frozenset({"seed"}),
        produces=frozenset({"ext2"}),
        writes=frozenset({WriteClaim.for_edge("CALLS_EXTERNAL")}),
    )
    with pytest.raises(ValueError, match="conflict"):
        app_runner.validate_parallel_manifests(
            [ResolveExternalCalls().manifest, ext2],
            app_runner.SEED_ARTIFACTS,
        )


def test_batch_failure_propagates_and_nothing_applies(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    view = seed_view()
    before = publish.normalize_view(view)
    _, external_stage = _stages_for(script)

    class _BoomSpansStage(Stage):
        manifest = DeriveSpans().manifest

        @override
        def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
            raise RuntimeError("stage exploded")

    with pytest.raises(RuntimeError, match="stage exploded"):
        app_runner.run_parallel(view, [_BoomSpansStage(), external_stage], ctx_for())
    # Input untouched; no partial composition escaped.
    assert publish.normalize_view(view) == before


# --- task 4: verify + publish -------------------------------------------------


def _check_pilot_subset(view: GraphView, root: Path) -> dict[str, list[str]]:
    nodes = view.nodes()
    edges = view.edges()
    prefix = root.as_posix().rstrip("/") + "/"
    funcs = [
        n
        for n in nodes.values()
        if "Function" in n.labels and str(n.props.get("path") or "").startswith(prefix)
    ]
    bad_spans = [
        f"{n.props.get('path')}:{n.props.get('line_number')}"
        for n in funcs
        if not isinstance((end := n.props.get("end_line")), int)
        or end < prop_int(n, "line_number")
    ]
    bad_edges: list[str] = []
    for edge in edges.values():
        if edge.type != "CALLS_EXTERNAL":
            continue
        start = nodes.get(edge.start)
        end = nodes.get(edge.end)
        if start is None or "Function" not in start.labels or not str(start.props.get("path") or "").startswith(prefix):
            bad_edges.append("edge with caller outside root or not a Function")
        elif end is None or "ExternalFunction" not in end.labels:
            bad_edges.append("edge -> missing ExternalFunction")
        elif not isinstance(edge.props.get("line_number"), int):
            bad_edges.append("CALLS_EXTERNAL missing line_number")
    bad_ext = [
        str(n.props.get("qualified_name") or "")
        for n in nodes.values()
        if "ExternalFunction" in n.labels and not n.props.get("qualified_name")
    ]
    return {"function_spans": bad_spans, "calls_external": bad_edges, "external_nodes": bad_ext}


def test_verify_pilot_accepts_good_graph(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    out, _ = app_runner.run_sequential(seed_view(), _stages_for(script), ctx_for())
    checks = _check_pilot_subset(out, FIXTURE)
    assert all(not failures for failures in checks.values()), checks


def test_verify_pilot_flags_bad_spans(tmp_path: Path) -> None:
    view = seed_view()  # SCIP seed: end_line == line_number, spans never ran
    checks = _check_pilot_subset(view, FIXTURE)
    assert not checks["function_spans"]
    key = function_key(view, "helper")
    bad = view.apply(SetProp(key, "end_line", 0))
    checks = _check_pilot_subset(bad, FIXTURE)
    assert checks["function_spans"]


def test_publish_then_query_roundtrip(tmp_path: Path) -> None:
    script = lsp_script(tmp_path)
    out, _ = app_runner.run_sequential(seed_view(), _stages_for(script), ctx_for())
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
