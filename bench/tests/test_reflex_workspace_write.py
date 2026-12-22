"""Bounded OCG write-segment evaluation and publication prevention."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cerberus_bench.reflex import external_scip, pilot, references, stubresolve
from cerberus_bench.reflex.callshape import CALLSHAPE_UPDATE, shape_rows
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.publish import read_view, write_view
from cerberus_bench.reflex.relate_session import connect
from cerberus_bench.reflex import workspace_write
from cerberus_bench.reflex.view import GraphView, UpsertNode
from cerberus_bench.reflex.workspace import OcgWorkspace
from cerberus_bench.reflex.workspace_write import evaluate_write_segment
from test_reflex_pilot_local import FIXTURE, make_index


def pre_callshape_view(tmp_path: Path) -> tuple[GraphView, Path]:
    """Build the exact pipeline state immediately before the callshape writer."""
    root = FIXTURE.resolve()
    scip = tmp_path / "index.scip"
    scip.write_bytes(make_index(root).SerializeToString())
    lsp = tmp_path / "lsp.json"
    lsp.write_text(json.dumps({"functions": {}}), encoding="utf-8")
    index = pilot.load_index(scip, root)
    seed = GraphView.seed_scip(index, root)
    ctx = pilot.Ctx(root=root, lsp_factory=lambda: ScriptedLsp(lsp), scip=index)
    view, _timings = pilot.run_sequential(
        seed, ["spans", "calls", "enrich", "imports", "params", "external"], ctx
    )
    root_args = ["--root", str(root)]
    scip_args = ["--scip", str(scip)]
    with connect(":memory:") as driver:
        write_view(view, driver)
        for stage in (external_scip, stubresolve, references):
            status = stage.main([*root_args, *scip_args, "--write"], graph_driver=driver)
            assert status == 0
        return read_view(driver), root


def test_callshape_write_segment_matches_relate_and_publishes_verified_graph(tmp_path: Path) -> None:
    view, root = pre_callshape_view(tmp_path)
    rows = shape_rows(root)
    assert len(rows) == 4

    report = evaluate_write_segment(
        view,
        "callshape",
        CALLSHAPE_UPDATE,
        {"rows": rows},
        directory=tmp_path / "published",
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
        assert Path(outcome["publish_path"]).is_file()


def test_workspace_error_prevents_publication(tmp_path: Path) -> None:
    view, _root = pre_callshape_view(tmp_path)
    target = tmp_path / "blocked"
    report = evaluate_write_segment(
        view,
        "elementid-write-probe",
        "MATCH ()-[r]->() WHERE elementId(r) = $rid SET r.probe = true RETURN count(r) AS n",
        {"rid": 1},
        directory=target,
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

    def divergent_snapshot(workspace: OcgWorkspace) -> GraphView:
        return original_snapshot(workspace).apply(
            UpsertNode(
                ("PublicationDivergence", "ocg-only"),
                frozenset({"PublicationDivergence"}),
                {"id": "ocg-only"},
            )
        )

    monkeypatch.setattr(OcgWorkspace, "snapshot", divergent_snapshot)
    target = tmp_path / "snapshot-blocked"
    report = evaluate_write_segment(
        view,
        "callshape",
        CALLSHAPE_UPDATE,
        {"rows": rows},
        directory=target,
    )

    assert report["verified"] is False
    assert report["snapshot_equal"] is False
    assert report["published"] is False
    assert report["prevention_reason"] == "engine snapshots differ"
    assert not target.exists() or not list(target.glob("*.rl"))


def test_post_publish_mismatch_is_not_finalized(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    view, root = pre_callshape_view(tmp_path)
    rows = shape_rows(root)
    real_publish = workspace_write.publish_view

    def corrupting_publish(published_view: GraphView, target: Path) -> None:
        real_publish(published_view, target)
        if "ocg" in target.name:
            with connect(target) as db:
                db.execute(
                    "CREATE (:File {path: 'post-publish-divergence.py', "
                    "name: 'post-publish-divergence.py', relative_path: 'post-publish-divergence.py', "
                    "language: 'python', is_dependency: false})"
                ).consume()

    monkeypatch.setattr(workspace_write, "publish_view", corrupting_publish)
    target = tmp_path / "post-publish-blocked"
    report = evaluate_write_segment(
        view,
        "callshape",
        CALLSHAPE_UPDATE,
        {"rows": rows},
        directory=target,
    )

    assert report["published"] is False
    assert report["published_equal"] is False
    assert report["prevention_reason"] == "published snapshots differ"
    assert not list(target.glob("*.rl"))
