"""OCG/Relate workspace seeding, read parity, and measurement contracts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cerberus_bench.reflex import pipeline, publish
from cerberus_bench.reflex.comparison import canonical_rows
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.view import UpsertEdge
from cerberus_bench.reflex.workspace import (
    UnsupportedEngineError,
    WorkspaceFactory,
    evaluate_read_parity,
    reflex_read_query_families,
)
from test_reflex_pilot_local import FIXTURE, make_index


@pytest.fixture(scope="module")
def rebuilt_view(tmp_path_factory):
    temporary = tmp_path_factory.mktemp("workspace-inputs")
    root = FIXTURE.resolve()
    scip = temporary / "index.scip"
    scip.write_bytes(make_index(root).SerializeToString())
    lsp = temporary / "lsp.json"
    lsp.write_text(json.dumps({"functions": {}}), encoding="utf-8")
    view, _timings = pipeline.rebuild(
        root,
        scip,
        lambda: ScriptedLsp(lsp),
        parallel=False,
    )
    stamped, _revision = pipeline.stamp_revision(view, root)
    return stamped


def test_workspace_factory_rejects_unknown_engines() -> None:
    with pytest.raises(UnsupportedEngineError, match="unsupported"):
        WorkspaceFactory().open("not-an-engine")


def test_seed_and_snapshot_roundtrip_preserves_parallel_edges(rebuilt_view) -> None:
    functions = sorted(
        key
        for key, node in rebuilt_view.nodes().items()
        if "Function" in node.labels
    )
    assert len(functions) >= 2
    probe = rebuilt_view.apply(
        UpsertEdge(
            ("PARITY_PROBE", functions[0], functions[1], 1),
            "PARITY_PROBE",
            functions[0],
            functions[1],
            {"probe": True},
        ),
        UpsertEdge(
            ("PARITY_PROBE", functions[0], functions[1], 2),
            "PARITY_PROBE",
            functions[0],
            functions[1],
            {"probe": True},
        ),
    )

    for engine in ("relate", "ocg"):
        workspace = WorkspaceFactory().open(engine)
        try:
            workspace.seed(probe)
            snapshot = workspace.snapshot()
        finally:
            workspace.close()
        assert publish.normalize_view(snapshot) == publish.normalize_view(probe)
        parallel = [edge for edge in snapshot.edges().values() if edge.type == "PARITY_PROBE"]
        assert len(parallel) == 2
        assert all(edge.start == functions[0] and edge.end == functions[1] for edge in parallel)


def test_execute_returns_named_rows_for_a_parameterized_read(rebuilt_view) -> None:
    workspace = WorkspaceFactory().open("ocg")
    try:
        workspace.seed(rebuilt_view)
        outcome = workspace.execute(
            "MATCH (f:Function {name: $name}) RETURN f.path AS path, f.params AS params",
            {"name": "helper"},
            access="read",
        )
    finally:
        workspace.close()
    assert outcome.diagnostic is None
    assert outcome.rows
    assert all(set(row) == {"path", "params"} for row in outcome.rows)
    assert {tuple(row["params"]) for row in outcome.rows} == {("x",)}


def test_read_parity_report_compares_actual_reflex_query_families(rebuilt_view, tmp_path: Path) -> None:
    reference = tmp_path / "reference.rl"
    publish.publish_view(rebuilt_view, reference)
    reference_bytes = reference.read_bytes()

    report = evaluate_read_parity(rebuilt_view, reflex_read_query_families(FIXTURE.resolve()))

    assert reference.read_bytes() == reference_bytes
    assert report["engines"]["relate"]["engine"] == "relate"
    assert report["engines"]["ocg"]["engine"] == "ocg"
    for engine in ("relate", "ocg"):
        measurements = report["engines"][engine]
        assert measurements["seed_seconds"] >= 0
        assert measurements["snapshot_seconds"] >= 0
        assert measurements["query_seconds"] >= 0
        assert measurements["peak_rss_bytes"] > 0
        assert measurements["memory_measurement"] == "isolated-subprocess"
        assert measurements["baseline_peak_rss_bytes"] > 0
        assert measurements["peak_rss_delta_bytes"] >= 0
    assert report["snapshot_equal"] is True

    families = report["families"]
    expected = {
        "caller-lookup",
        "reference-lookup",
        "containment-read",
        "inheritance-traversal",
        "verifier-imports",
        "unwind-parameter-map",
        "properties-labels-read",
        "edge-element-id-lookup",
        "verifier-chunks",
        "required-property-verification",
    }
    assert expected <= set(families)
    for name in (
        "caller-lookup",
        "reference-lookup",
        "containment-read",
        "inheritance-traversal",
        "verifier-imports",
        "unwind-parameter-map",
        "properties-labels-read",
    ):
        assert families[name]["relate"]["status"] == "pass"
        assert families[name]["ocg"]["status"] == "pass"
        assert families[name]["equal"] is True
    assert families["caller-lookup"]["row_count"] > 0
    assert families["reference-lookup"]["row_count"] > 0
    assert families["inheritance-traversal"]["row_count"] > 0
    assert families["reference-lookup"]["vacuous"] is False
    assert families["inheritance-traversal"]["vacuous"] is False
    assert set(families["reference-lookup"]["relations"]) >= {
        "REFERENCES",
        "REFERENCES_EXTERNAL",
    }
    assert families["containment-read"]["row_count"] > 0
    assert families["unwind-parameter-map"]["row_count"] == 2
    assert families["edge-element-id-lookup"]["relate"]["status"] == "pass"
    assert families["edge-element-id-lookup"]["ocg"]["status"] == "error"
    assert "elementid" in families["edge-element-id-lookup"]["ocg"]["diagnostic"].lower()

    # These are capability findings, not silent parity claims: OCG 0.4.6 has
    # no elementId() and cannot parse Neo4j/Relate's typed-property syntax.
    assert families["verifier-chunks"]["relate"]["status"] == "pass"
    assert families["verifier-chunks"]["ocg"]["status"] == "error"
    assert "elementid" in families["verifier-chunks"]["ocg"]["diagnostic"].lower()
    assert families["required-property-verification"]["ocg"]["status"] == "error"
    assert families["required-property-verification"]["equal"] is False
    assert report["capability_failures"]["ocg"]


def test_variable_length_inheritance_semantics_are_nonvacuous() -> None:
    from cerberus_bench.reflex.view import GraphView, Node, UpsertEdge, UpsertNode, symbol_key

    path = FIXTURE.resolve().joinpath("beta.py").as_posix()
    def class_node(name, line):
        key = symbol_key("Class", name, path, line, 1)
        return key, frozenset({"Class"}), {
            "name": name,
            "path": path,
            "line_number": line,
            "end_line": line + 1,
            "occurrence_index": 1,
            "lang": "python",
            "is_dependency": False,
        }

    base = class_node("Base", 8)
    middle = class_node("Middle", 20)
    leaf = class_node("Leaf", 24)
    view = GraphView.empty().apply(
        UpsertNode(*base),
        UpsertNode(*middle),
        UpsertNode(*leaf),
        UpsertEdge(("INHERITS", middle[0], base[0]), "INHERITS", middle[0], base[0], {}),
        UpsertEdge(("INHERITS", leaf[0], middle[0]), "INHERITS", leaf[0], middle[0], {}),
    )
    query = """
    MATCH (base:Class {path: $path, line_number: $line})
    MATCH (impl:Class)-[:INHERITS*1..10]->(base)
    RETURN impl.path AS path, impl.line_number AS line
    """
    outcomes = []
    for engine in ("relate", "ocg"):
        workspace = WorkspaceFactory().open(engine)
        try:
            workspace.seed(view)
            outcome = workspace.execute(query, {"path": path, "line": 8}, access="read")
        finally:
            workspace.close()
        assert outcome.diagnostic is None
        outcomes.append(outcome.rows)
    assert canonical_rows(outcomes[0]) == canonical_rows(outcomes[1])
    assert {row["line"] for row in outcomes[1]} == {20, 24}


def test_canonical_row_comparison_excludes_ocg_engine_ids(rebuilt_view) -> None:
    workspace = WorkspaceFactory().open("ocg")
    try:
        workspace.seed(rebuilt_view)
        outcome = workspace.execute(
            "MATCH (f:Function {name: $name}) RETURN f AS node, elementId(f) AS engine_id",
            {"name": "helper"},
            access="read",
        )
    finally:
        workspace.close()
    if outcome.diagnostic is not None:
        assert "elementid" in outcome.diagnostic.message.lower()
        return
    rows = canonical_rows(outcome.rows)
    assert rows
    assert all(not any(key == "engine_id" for key, _value in row) for row in rows)


def test_seed_uses_cypher_null_property_semantics() -> None:
    from cerberus_bench.reflex.view import GraphView, UpsertEdge, UpsertNode, symbol_key

    path = FIXTURE.resolve().joinpath("beta.py").as_posix()
    first = symbol_key("Function", "first", path, 1, 1)
    second = symbol_key("Function", "second", path, 2, 1)
    props = {
        "name": "first",
        "path": path,
        "line_number": 1,
        "occurrence_index": 1,
        "optional": None,
    }
    second_props = {**props, "name": "second", "line_number": 2}
    view = GraphView.empty().apply(
        UpsertNode(first, frozenset({"Function"}), props),
        UpsertNode(second, frozenset({"Function"}), second_props),
        UpsertEdge(
            ("CALLS", first, second, 3, 4, "null-probe"),
            "CALLS",
            first,
            second,
            {"line_number": 3, "optional": None},
        ),
    )
    outcomes = []
    for engine in ("relate", "ocg"):
        workspace = WorkspaceFactory().open(engine)
        try:
            workspace.seed(view)
            outcome = workspace.execute(
                """
                MATCH (a)-[r:CALLS]->(b)
                RETURN properties(a) AS node_props, properties(r) AS edge_props
                """,
                access="read",
            )
        finally:
            workspace.close()
        assert outcome.diagnostic is None
        outcomes.append(outcome.rows)
    assert canonical_rows(outcomes[0]) == canonical_rows(outcomes[1])
    row = outcomes[1][0]
    assert "optional" not in row["node_props"]
    assert "optional" not in row["edge_props"]
