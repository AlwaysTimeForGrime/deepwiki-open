"""Comparison-input and canonical-equality tests for analyzer/workspace evaluation."""

from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path

import pytest
import relate

from cerberus_bench.reflex.app.evaluation import (
    ComparisonInputs,
    canonical_rows,
    compare_rebuilds,
    coverage_report,
    pinned_comparison_inputs,
    portable_normalized_view,
    source_manifest,
)
from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
from cerberus_bench.reflex.adapters.relate import publish
from support.scip import encode_index, write_index
from test_reflex_pilot_local import FIXTURE, make_index


def _write_inputs(tmp_path: Path):
    root = FIXTURE.resolve()
    index = make_index(root)
    scip = tmp_path / "index.scip"
    write_index(scip, index)
    lsp = tmp_path / "lsp.json"
    lsp.write_text(json.dumps({"functions": {}}), encoding="utf-8")
    base = tmp_path / "base.rl"
    inputs = ComparisonInputs(
        root=root,
        manifest=source_manifest(root),
        scip=scip,
        lsp_script=lsp,
        base=base,
        index=index,
    )
    return inputs


def test_source_manifest_is_explicit_stable_and_content_bound(tmp_path: Path) -> None:
    root = FIXTURE.resolve()
    manifest = source_manifest(root)
    assert manifest == source_manifest(root)
    assert tuple(row["path"] for row in manifest) == ("alpha.py", "beta.py", "gamma.py")
    assert all(row["sha256"] and row["bytes"] > 0 for row in manifest)

    altered = tmp_path / "root"
    altered.mkdir()
    for row in manifest:
        (altered / row["path"]).write_bytes((root / row["path"]).read_bytes())
    assert source_manifest(altered) == manifest
    beta = altered / "beta.py"
    beta.write_text(beta.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert source_manifest(altered) != manifest


@pytest.mark.usefixtures("replay_typeshed")
def test_pinned_repository_workload_has_saved_inputs_and_relate_baseline(tmp_path: Path) -> None:
    workload = Path(__file__).parent / "fixtures" / "reflex_comparison_workload"
    manifest_path = workload / "manifest.json"
    scip_template = workload / "index.scip"
    lsp_input = workload / "lsp.json"
    baseline_path = workload / "base-graph.normalized.json"
    for path in (manifest_path, scip_template, lsp_input, baseline_path):
        assert path.is_file(), path

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest == list(source_manifest(FIXTURE.resolve()))
    inputs = pinned_comparison_inputs(
        workload, FIXTURE.resolve(), tmp_path, decoder=PyreflyScipDecoder()
    )
    assert inputs.scip.is_file()
    assert inputs.lsp_script.is_file()
    assert inputs.manifest == tuple(manifest)

    report = compare_rebuilds(
        inputs,
    )
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert report["equal_content"] is True
    assert report["equal_coverage"] is True

    def strings(value: object) -> Iterator[str]:
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)
        elif isinstance(value, dict):
            for item in value.values():
                yield from strings(item)

    typeshed_paths = [
        item
        for item in strings(baseline)
        if "/typeshed/" in item or item.startswith("<typeshed>/")
    ]
    assert typeshed_paths
    assert all(item.startswith("<typeshed>/") for item in typeshed_paths)
    assert FIXTURE.resolve().as_posix() not in json.dumps(baseline)

    view, _timings = pipeline.rebuild(
        FIXTURE.resolve(),
        inputs.index,
        lambda: ScriptedLsp(inputs.lsp_script),
        parallel=False,
    )
    stamped, _revision = pipeline.stamp_revision(view, FIXTURE.resolve())
    assert portable_normalized_view(stamped, FIXTURE.resolve()) == baseline


def test_canonical_rows_exclude_engine_ids_and_preserve_duplicate_counts() -> None:
    db = relate.connect(":memory:")
    try:
        db.execute("CREATE (f:Function {name:'f', path:'p.py', line_number:1, occurrence_index:0})").consume()
        db.execute("CREATE (g:Function {name:'g', path:'p.py', line_number:2, occurrence_index:0})").consume()
        db.execute(
            "MATCH (a:Function {name:'f'}), (b:Function {name:'g'}) "
            "CREATE (a)-[:CALLS {line_number:3, source:'one'}]->(b), "
            "(a)-[:CALLS {line_number:3, source:'one'}]->(b)"
        ).consume()
        relate_rows = list(
            db.execute(
                "MATCH (a)-[r:CALLS]->(b) RETURN a AS node, r AS edge, "
                "elementId(a) AS engine_id, r.source AS source"
            )
        )
    finally:
        db.close()

    ocg_rows = [
        {
            "node": {
                "id": 900 + index,
                "labels": ["Function"],
                "properties": {"name": "f", "path": "p.py", "line_number": 1, "occurrence_index": 0},
            },
            "edge": {
                "id": 800 + index,
                "start_node_id": 900 + index,
                "end_node_id": 42,
                "type": "CALLS",
                "properties": {"line_number": 3, "source": "one"},
            },
            "engine_id": f"ocg-{index}",
            "source": "one",
        }
        for index in range(2)
    ]

    assert canonical_rows(relate_rows) == canonical_rows(ocg_rows)
    assert len(canonical_rows(ocg_rows)) == 2
    assert len(set(canonical_rows(ocg_rows))) == 1  # duplicates survive canonical sorting


def test_canonical_rows_total_order_distinguishes_null_bool_and_integer() -> None:
    rows = canonical_rows([
        {"value": None},
        {"value": 0},
        {"value": False},
        {"value": 1},
        {"value": True},
        {"value": "0"},
    ])

    assert len(rows) == 6
    assert len(set(rows)) == 6
    assert canonical_rows([{"value": True}]) != canonical_rows([{"value": 1}])
    assert canonical_rows([{"value": False}]) != canonical_rows([{"value": 0}])


def test_canonical_rows_treats_label_collections_as_unordered() -> None:
    columns = frozenset({"labels"})
    first = canonical_rows([{"labels": ["Class", "ReflexNode"], "name": "x"}], unordered_columns=columns)
    second = canonical_rows([{"labels": ["ReflexNode", "Class"], "name": "x"}], unordered_columns=columns)

    assert first == second


def test_canonical_rows_preserve_order_and_type_for_data_named_labels() -> None:
    assert canonical_rows([{"labels": ["a", "b"]}]) != canonical_rows([{"labels": ["b", "a"]}])
    columns = frozenset({"labels"})
    assert canonical_rows([{"labels": [1]}], unordered_columns=columns) != canonical_rows(
        [{"labels": ["1"]}], unordered_columns=columns,
    )
    assert len(canonical_rows([{"v": {"property": 1}}, {"v": "value"}])) == 2


def test_canonical_rows_compares_relationship_endpoints_without_engine_ids() -> None:
    relate_rows = [
        {
            "start": {"id": 10, "labels": ["Function"], "properties": {"name": "f", "path": "p.py", "line_number": 1}},
            "edge": {"id": 20, "start_node_id": 10, "end_node_id": 11, "type": "CALLS", "properties": {"line_number": 2}},
            "end": {"id": 11, "labels": ["Function"], "properties": {"name": "g", "path": "p.py", "line_number": 3}},
        }
    ]
    renumbered = [
        {
            "start": {"id": 910, "labels": ["Function"], "properties": {"name": "f", "path": "p.py", "line_number": 1}},
            "edge": {"id": 920, "start_node_id": 910, "end_node_id": 911, "type": "CALLS", "properties": {"line_number": 2}},
            "end": {"id": 911, "labels": ["Function"], "properties": {"name": "g", "path": "p.py", "line_number": 3}},
        }
    ]
    reversed_endpoints = [
        {
            "start": {"id": 910, "labels": ["Function"], "properties": {"name": "f", "path": "p.py", "line_number": 1}},
            "edge": {"id": 920, "start_node_id": 911, "end_node_id": 910, "type": "CALLS", "properties": {"line_number": 2}},
            "end": {"id": 911, "labels": ["Function"], "properties": {"name": "g", "path": "p.py", "line_number": 3}},
        }
    ]

    assert canonical_rows(relate_rows) == canonical_rows(renumbered)
    assert canonical_rows(relate_rows) != canonical_rows(reversed_endpoints)


def test_matching_inputs_rebuild_twice_with_same_content_coverage_and_timings(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path)

    report = compare_rebuilds(
        inputs,
    )

    assert report["equal_content"] is True
    assert report["equal_coverage"] is True
    assert report["first"]["revision"] == report["second"]["revision"]
    for side in ("first", "second"):
        assert report[side]["workspace_seconds"] > 0
        assert report[side]["publication_seconds"] is None
        assert report[side]["wall_seconds"] > report[side]["workspace_seconds"]
        assert report[side]["stage_timings"]["verify"] > 0
        assert report[side]["coverage"]["edge_types"]["CALLS"] == 3
    assert inputs.scip.is_file() and inputs.lsp_script.is_file()
    assert not inputs.base.exists()  # comparison is side-effect free unless publication is requested


def test_comparison_can_publish_baseline_once_with_separate_publication_time(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path)

    report = compare_rebuilds(
        inputs,
        publish_first=True,
        graph_store=RelateStore(),
    )

    assert inputs.base.is_file()
    assert report["first"]["publication_seconds"] is not None
    assert report["second"]["publication_seconds"] is None
    with RelateDriver.connect(inputs.base) as db:
        published = publish.read_view(db)
    rebuilt, _ = pipeline.rebuild(
        inputs.root,
        inputs.index,
        lambda: ScriptedLsp(inputs.lsp_script),
        parallel=False,
    )
    stamped, revision = pipeline.stamp_revision(rebuilt, inputs.root)
    assert revision == report["first"]["revision"]
    assert publish.normalize_view(published) == publish.normalize_view(stamped)
    assert coverage_report(published) == report["first"]["coverage"]
