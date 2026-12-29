"""Slice 5: graph-native call-shape stage parity and cutover semantics."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex.adapters.relate import publish
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.pipeline.runner import (
    SEED_ARTIFACTS,
    apply_result,
    run_sequential,
)
from cerberus_bench.reflex.app.pipeline.stages import (
    DeriveCallShapes,
    DeriveReferences,
    DeriveVerify,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.helpers import callshape as callshape_mod
from cerberus_bench.reflex.helpers.callshape import ShapeRow, shape_rows
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.pipeline.stage import StageContext, StageResult
from cerberus_bench.reflex.adapters.evaluation import RelateWorkspace
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index
from test_reflex_workspace_write import _CALLSHAPE_UPDATE, pre_callshape_view

_CALLSHAPE_AVAILABLE = SEED_ARTIFACTS | {"calls", "external", "external_scip"}


def _cypher_reference(
    view: GraphView, root: Path
) -> tuple[GraphSnapshot, int, list[ShapeRow]]:
    """Run the legacy CALLSHAPE_UPDATE against the same graph and source."""
    rows = shape_rows(root)
    workspace = RelateWorkspace()
    try:
        workspace.seed(view)
        outcome = workspace.execute(_CALLSHAPE_UPDATE, {"rows": rows}, access="write")
        assert outcome.diagnostic is None
        written = sum(
            val for row in outcome.rows if isinstance((val := row.get("n")), int)
        )
        return workspace.snapshot(), written, rows
    finally:
        workspace.close()


def test_derive_call_shapes_matches_cypher_update(tmp_path: Path) -> None:
    view, root = pre_callshape_view(tmp_path)
    reference, written, rows = _cypher_reference(view, root)
    assert len(rows) == 4
    assert written == 3

    stage = DeriveCallShapes()
    result, _timings = run_sequential(
        view,
        [stage],
        StageContext(root=root),
        available=_CALLSHAPE_AVAILABLE,
    )
    assert result.meta["callshape"] == {"rows": len(rows), "stamped": written}
    assert publish.normalize_view(result) == publish.normalize_view(reference)


def _shape_row(
    call_line: int, call_col: int, **overrides: object
) -> dict[str, object]:
    row: dict[str, object] = {
        "path": "a.py",
        "caller_line": 1,
        "call_line": call_line,
        "call_col": call_col,
        "arg_count": 2,
        "kw_count": 1,
        "kw_names": ["flag"],
        "star_args": True,
        "receiver_kind": "attribute:name",
    }
    row.update(overrides)
    return row


def _callers_view() -> GraphView:
    labels = frozenset({"Function"})
    caller, twin, other_caller, target, external = (
        ("Function", name) for name in ("caller", "twin", "other", "target", "ext")
    )
    external = ("ExternalFunction", "qualified.ext")
    return GraphView.empty().apply(
        UpsertNode(caller, labels, {"name": "caller", "path": "a.py", "line_number": 1}),
        UpsertNode(twin, labels, {"name": "twin", "path": "a.py", "line_number": 1}),
        UpsertNode(
            other_caller, labels, {"name": "other", "path": "a.py", "line_number": 9}
        ),
        UpsertNode(target, labels, {"name": "target", "path": "b.py", "line_number": 1}),
        UpsertNode(external, frozenset({"ExternalFunction"}), {"qualified_name": "qualified.ext"}),
        # Parallel CALLS edges from two same-(path, line) callers to one target.
        UpsertEdge(
            ("calls-a",), "CALLS", caller, target,
            {"line_number": 2, "call_col": 4, "confidence_label": "EXTRACTED"},
        ),
        UpsertEdge(
            ("calls-b",), "CALLS", twin, target,
            {"line_number": 2, "call_col": 4},
        ),
        # Same endpoints, different call site: must not match the row.
        UpsertEdge(
            ("calls-c",), "CALLS", caller, target,
            {"line_number": 5, "call_col": 4},
        ),
        # Null call_col never matches, mirroring Cypher null semantics.
        UpsertEdge(
            ("calls-null",), "CALLS", caller, target, {"line_number": 2},
        ),
        # CALLS_EXTERNAL is stamped too.
        UpsertEdge(
            ("calls-ext",), "CALLS_EXTERNAL", caller, external,
            {"line_number": 7, "call_col": 1, "source": "lsp"},
        ),
        # A non-call edge at matching coordinates is untouched.
        UpsertEdge(
            ("refs",), "REFERENCES", caller, target,
            {"line_number": 2, "call_col": 4},
        ),
    )


def test_stage_matches_edges_by_caller_and_call_site(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rows = [
        _shape_row(2, 4),
        _shape_row(7, 1),
        _shape_row(3, 9),  # no edge at these coordinates
    ]

    def _shape_rows(_root: Path) -> list[dict[str, object]]:
        return rows

    monkeypatch.setattr(callshape_mod, "shape_rows", _shape_rows)
    view = _callers_view()
    stage = DeriveCallShapes()
    result = stage.run(view, StageContext(root=tmp_path))
    stamped = apply_result(view, stage, result)

    nodes, edges = stamped.materialize()
    props = {key: edge.props for key, edge in edges.items()}
    for key in (("calls-a",), ("calls-b",), ("calls-ext",)):
        assert props[key]["arg_count"] == 2
        assert props[key]["kw_count"] == 1
        assert props[key]["kw_names"] == ["flag"]
        assert props[key]["star_args"] is True
        assert props[key]["receiver_kind"] == "attribute:name"
    # Previously stored properties outside the five shape fields survive.
    assert props[("calls-a",)]["confidence_label"] == "EXTRACTED"
    assert props[("calls-ext",)]["source"] == "lsp"
    # Non-matching edges keep no shape properties.
    for key in (("calls-c",), ("calls-null",), ("refs",)):
        assert "arg_count" not in props[key]
    assert result.meta["callshape"]["stamped"] == 3
    assert nodes  # sanity: the working copy still holds the seeded nodes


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


def test_references_stage_failure_leaves_target_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args, target = _publish_args(tmp_path)

    def boom(
        self: DeriveReferences, graph: GraphView, context: StageContext
    ) -> StageResult:
        raise RuntimeError("reference derivation failed")

    monkeypatch.setattr(DeriveReferences, "run", boom)
    with pytest.raises(RuntimeError, match="reference derivation failed"):
        pipeline.main(
            args,
            decoder=PyreflyScipDecoder(),
            graph_store=RelateStore(),
        )
    assert target.read_bytes() == b"existing snapshot"


def test_callshape_stage_failure_leaves_target_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args, target = _publish_args(tmp_path)

    def boom(root: Path) -> list[dict[str, object]]:
        raise RuntimeError("source extraction failed")

    monkeypatch.setattr(callshape_mod, "shape_rows", boom)
    with pytest.raises(RuntimeError, match="source extraction failed"):
        pipeline.main(
            args,
            decoder=PyreflyScipDecoder(),
            graph_store=RelateStore(),
        )
    assert target.read_bytes() == b"existing snapshot"


def test_verify_failure_leaves_target_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing verify report rejects the build before stamp or publish."""
    args, target = _publish_args(tmp_path)

    def failing_run(
        self: DeriveVerify, graph: GraphView, context: StageContext
    ) -> StageResult:
        return StageResult(
            meta={
                "verify": {
                    "ok": False,
                    "imports": {"failures": 1},
                    "chunks": {"invalid": 0},
                    "typed_props": {"violations": 0},
                }
            }
        )

    monkeypatch.setattr(DeriveVerify, "run", failing_run)
    with pytest.raises(ValueError, match="verify failed"):
        pipeline.main(
            args,
            decoder=PyreflyScipDecoder(),
            graph_store=RelateStore(),
        )
    assert target.read_bytes() == b"existing snapshot"
