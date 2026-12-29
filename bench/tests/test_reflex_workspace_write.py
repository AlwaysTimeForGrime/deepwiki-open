"""Bounded OCG write-segment evaluation and publication prevention."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
from cerberus_bench.reflex.adapters.relate.publish import read_view, write_view
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.app.pipeline.runner import run_sequential
from cerberus_bench.reflex.app.pipeline.stages import (
    DeriveExternalScip,
    DeriveReferences,
    DeriveSpans,
    DeriveStubResolve,
    EnrichInheritance,
    ExtractParams,
    InferCallEdges,
    ResolveExternalCalls,
    ResolveImports,
)
from cerberus_bench.reflex.helpers.callshape import shape_rows
from cerberus_bench.reflex.model.pipeline.stage import StageContext
from support.relate_legacy import connect_legacy_relate
from cerberus_bench.reflex.adapters.evaluation import (
    DefaultWorkspaceFactory,
    OcgWorkspace,
    RelateSnapshotArchiver,
)
from cerberus_bench.reflex.app.evaluation import write_segment as workspace_write
from cerberus_bench.reflex.app.evaluation.write_segment import evaluate_write_segment
from cerberus_bench.reflex.app.pipeline.seed import seed_view
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import NodeKey
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index


_CALLSHAPE_UPDATE = """
UNWIND $rows AS row
MATCH (f:Function {path: row.path, line_number: row.caller_line})
MATCH (f)-[r]->()
WHERE type(r) IN ['CALLS', 'CALLS_EXTERNAL']
    AND r.line_number = row.call_line AND r.call_col = row.call_col
SET r.arg_count = row.arg_count, r.kw_count = row.kw_count,
    r.kw_names = row.kw_names,
    r.star_args = row.star_args, r.receiver_kind = row.receiver_kind
RETURN count(r) AS n
"""


def _no_isolated_metrics(_payload: object, **_kwargs: object) -> dict[str, object]:
    return {
        "memory_measurement": "stub",
        "baseline_peak_rss_bytes": 0,
        "peak_rss_bytes": 0,
        "peak_rss_delta_bytes": 0,
        "memory_probe_error": None,
    }


def pre_callshape_view(tmp_path: Path) -> tuple[GraphView, Path]:
    """Build the exact pipeline state immediately before the callshape writer."""
    root = FIXTURE.resolve()
    scip = tmp_path / "index.scip"
    write_index(scip, make_index(root))
    lsp = tmp_path / "lsp.json"
    lsp.write_text(json.dumps({"functions": {}}), encoding="utf-8")
    index = PyreflyScipDecoder().decode(scip, expected_root=root)
    seed = seed_view(index, root)

    def _lsp_factory() -> ScriptedLsp:
        return ScriptedLsp(lsp)

    ctx = StageContext(root=root, scip=index)
    view, _timings = run_sequential(
        seed,
        [
            DeriveSpans(),
            InferCallEdges(),
            EnrichInheritance(),
            ResolveImports(),
            ExtractParams(),
            ResolveExternalCalls(lsp_factory=_lsp_factory),
            DeriveExternalScip(),
            DeriveStubResolve(),
            DeriveReferences(),
        ],
        ctx,
    )
    return view, root


def test_callshape_write_segment_matches_relate_and_publishes_verified_graph(tmp_path: Path) -> None:
    view, root = pre_callshape_view(tmp_path)
    rows = shape_rows(root)
    assert len(rows) == 4

    report = evaluate_write_segment(
        view,
        "callshape",
        _CALLSHAPE_UPDATE,
        {"rows": rows},
        directory=tmp_path / "published",
        factory=DefaultWorkspaceFactory(),
        archiver=RelateSnapshotArchiver(),
    )

    assert report["segment"] == "callshape"
    assert report["verified"] is True
    assert report["snapshot_equal"] is True
    assert report["published"] is True
    assert report["published_equal"] is True
    assert report["prevention_reason"] is None
    assert report["evaluation_wall_seconds"] >= max(
        report["engines"][engine]["end_to_end_seconds"] for engine in ("relate", "ocg")
    )
    for engine in ("relate", "ocg"):
        outcome = report["engines"][engine]
        assert outcome["diagnostic"] is None
        assert outcome["written_count"] == 3
        assert outcome["seed_seconds"] >= 0
        assert outcome["execute_seconds"] >= 0
        assert outcome["snapshot_seconds"] >= 0
        assert outcome["publish_seconds"] >= 0
        expected_path = (
            outcome["open_seconds"]
            + outcome["seed_seconds"]
            + outcome["execute_seconds"]
            + outcome["snapshot_seconds"]
            + outcome["publish_seconds"]
        )
        assert abs(outcome["end_to_end_seconds"] - expected_path) < 0.005
        assert outcome["peak_rss_bytes"] > 0
        assert outcome["memory_measurement"] == "isolated-subprocess"
        assert outcome["baseline_peak_rss_bytes"] > 0
        assert outcome["peak_rss_delta_bytes"] >= 0
        assert [row["caller_line"] for row in outcome["unmatched_input_rows"]] == [6]
        publish_path = outcome["publish_path"]
        assert publish_path is not None
        assert Path(publish_path).is_file()
    paths = [
        Path(p)
        for engine in ("relate", "ocg")
        if (p := report["engines"][engine]["publish_path"]) is not None
    ]
    assert len(paths) == 2
    assert paths[0].parent == paths[1].parent


def test_workspace_error_prevents_publication(tmp_path: Path) -> None:
    view, _root = pre_callshape_view(tmp_path)
    target = tmp_path / "blocked"
    report = evaluate_write_segment(
        view,
        "elementid-write-probe",
        "MATCH ()-[r]->() WHERE elementId(r) = $rid SET r.probe = true RETURN count(r) AS n",
        {"rid": 1},
        directory=target,
        factory=DefaultWorkspaceFactory(),
        archiver=RelateSnapshotArchiver(),
    )

    assert report["verified"] is False
    assert report["published"] is False
    assert report["prevention_reason"]
    assert report["engines"]["ocg"]["diagnostic"] is not None
    assert "elementid" in report["engines"]["ocg"]["diagnostic"].lower()
    assert not target.exists() or not list(target.glob("*.rl"))


def test_snapshot_mismatch_prevents_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    view, root = pre_callshape_view(tmp_path)
    rows = shape_rows(root)
    original_snapshot = OcgWorkspace.snapshot

    def divergent_snapshot(workspace: OcgWorkspace) -> GraphSnapshot:
        snap = original_snapshot(workspace)
        mutated = GraphView.from_records(snap.nodes, snap.edges).apply(
            UpsertNode(
                ("PublicationDivergence", "ocg-only"),
                frozenset({"PublicationDivergence"}),
                {"id": "ocg-only"},
            )
        )
        return GraphSnapshot.from_graph(mutated)

    monkeypatch.setattr(OcgWorkspace, "snapshot", divergent_snapshot)
    target = tmp_path / "snapshot-blocked"
    report = evaluate_write_segment(
        view,
        "callshape",
        _CALLSHAPE_UPDATE,
        {"rows": rows},
        directory=target,
        factory=DefaultWorkspaceFactory(),
        archiver=RelateSnapshotArchiver(),
    )

    assert report["verified"] is False
    assert report["snapshot_equal"] is False
    assert report["published"] is False
    assert report["prevention_reason"] == "engine snapshots differ"
    assert not target.exists() or not list(target.glob("*.rl"))


def test_post_publish_mismatch_is_not_finalized(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    view, root = pre_callshape_view(tmp_path)
    rows = shape_rows(root)
    archiver = RelateSnapshotArchiver()
    real_publish = archiver.publish_snapshot

    def corrupting_publish(published_view: GraphSnapshot, target: Path) -> Path:
        out = real_publish(published_view, target)
        if "ocg" in target.name:
            with RelateDriver.connect(target) as db:
                db.execute(
                    "CREATE (:File {path: 'post-publish-divergence.py', "
                    "name: 'post-publish-divergence.py', relative_path: 'post-publish-divergence.py', "
                    "language: 'python', is_dependency: false})"
                ).consume()
        return out

    monkeypatch.setattr(archiver, "publish_snapshot", corrupting_publish)
    target = tmp_path / "post-publish-blocked"
    report = evaluate_write_segment(
        view,
        "callshape",
        _CALLSHAPE_UPDATE,
        {"rows": rows},
        directory=target,
        factory=DefaultWorkspaceFactory(),
        archiver=archiver,
    )

    assert report["published"] is False
    assert report["published_equal"] is False
    assert report["prevention_reason"] == "published snapshots differ"
    assert not list(target.glob("*.rl"))


def test_finalization_failure_keeps_previous_run_and_cleans_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prior = tmp_path / "prior-run"
    prior.mkdir()
    (prior / "relate.rl").write_bytes(b"previous result")
    (prior / "ocg.rl").write_bytes(b"previous result")

    def fail_rename(path: Path, destination: Path) -> None:
        assert path.name == "snapshots"
        assert {file.name for file in path.glob("*.rl")} == {"probe-relate.rl", "probe-ocg.rl"}
        raise PermissionError("final destination blocked")

    monkeypatch.setattr(Path, "rename", fail_rename)
    monkeypatch.setattr(workspace_write, "measure_isolated", _no_isolated_metrics)
    report = evaluate_write_segment(
        GraphView.empty(),
        "probe",
        "RETURN 0 AS n",
        {},
        directory=tmp_path,
        factory=DefaultWorkspaceFactory(),
        archiver=RelateSnapshotArchiver(),
    )
    assert report["verified"] is False
    assert report["published"] is False
    assert report["prevention_reason"] == "publication finalization failed"
    assert all(engine["publish_path"] is None for engine in report["engines"].values())
    assert list(tmp_path.iterdir()) == [prior]
    assert (prior / "relate.rl").read_bytes() == b"previous result"
    assert (prior / "ocg.rl").read_bytes() == b"previous result"


def test_unmatched_callshape_respects_shared_callers_and_null_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(workspace_write, "measure_isolated", _no_isolated_metrics)
    caller: NodeKey = ("Function", "caller")
    other: NodeKey = ("Function", "other")
    target: NodeKey = ("Function", "target")
    labels = frozenset({"Function"})
    view = GraphView.empty().apply(
        UpsertNode(caller, labels, {"name": "caller", "path": "a.py", "line_number": 1}),
        UpsertNode(other, labels, {"name": "other", "path": "a.py", "line_number": 1}),
        UpsertNode(target, labels, {"name": "target", "path": "b.py", "line_number": 1}),
        UpsertEdge(("match",), "CALLS", caller, target, {"line_number": 2, "call_col": 0}),
        UpsertEdge(("missing",), "CALLS", caller, target, {"line_number": 3}),
    )
    rows: list[dict[str, object]] = [
        {"path": "a.py", "caller_line": 1, "call_line": line, "call_col": 0,
         "arg_count": 1, "kw_count": 0, "kw_names": [], "star_args": False, "receiver_kind": "name"}
        for line in (2, 3)
    ]
    report = evaluate_write_segment(
        view,
        "callshape",
        _CALLSHAPE_UPDATE,
        {"rows": rows},
        factory=DefaultWorkspaceFactory(),
    )
    for engine in report["engines"].values():
        assert engine["written_count"] == 1
        assert engine["unmatched_input_rows"] == [rows[1]]


def test_write_segment_rejects_output_path_as_segment_name(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="single output name"):
        evaluate_write_segment(
            GraphView.empty(),
            "C:elsewhere",
            "RETURN 0 AS n",
            {},
            directory=tmp_path,
            factory=DefaultWorkspaceFactory(),
            archiver=RelateSnapshotArchiver(),
        )
