"""OCG/Relate workspace seeding, read parity, and measurement contracts."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex.adapters.relate import publish
from cerberus_bench.reflex.adapters.evaluation import DefaultWorkspaceFactory
from cerberus_bench.reflex.app.evaluation import (
    EDGE_LOOKUP_FAMILY,
    edge_lookup_probe,
    evaluate_read_parity,
    reflex_read_query_families,
)
from cerberus_bench.reflex.model.graph.canonical import canonical_rows
from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import NodeKey
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot
from cerberus_bench.reflex.ports.evaluation import (
    QueryOutcome,
    ReadQueryFamily,
    UnsupportedEngineError,
)
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index


@pytest.mark.parametrize("engine", ["relate", "ocg"])
def test_workspace_execute_rejects_invalid_access(engine: str) -> None:
    workspace = DefaultWorkspaceFactory().open(engine)
    try:
        with pytest.raises(ValueError, match="workspace access must be 'read' or 'write'"):
            workspace.execute("RETURN 1", access="invalid")
    finally:
        workspace.close()


def test_read_memory_probe_accepts_read_only_parameters() -> None:
    family = ReadQueryFamily("parameter", "RETURN $value AS value", MappingProxyType({"value": 42}))
    report = evaluate_read_parity(
        GraphView.empty(),
        [family],
        engines=("relate",),
        factory=DefaultWorkspaceFactory(),
    )
    assert report["families"]["parameter"]["row_count"] == 1
    assert report["engines"]["relate"]["memory_probe_error"] is None


def _stub_probe_workspace() -> Any:
    class StubWorkspace:
        engine = "stub"

        def seed(self, view: object) -> None:
            pass

        def execute(
            self,
            query: str,
            params: Any = None,
            *,
            access: str = "read",
        ) -> QueryOutcome:
            return QueryOutcome()

        def snapshot(self) -> GraphSnapshot:
            return GraphSnapshot(nodes={}, edges={}, base_revision=None)

        def close(self) -> None:
            pass

    return StubWorkspace()


def test_memory_probe_child_uses_injected_workspace_factory(tmp_path: Path) -> None:
    """The probe body opens workspaces through the factory it is given."""
    import pickle

    from cerberus_bench.reflex.app.evaluation import memory_probe

    opened: list[str] = []

    class StubFactory:
        def open(self, engine: str, config: Any = None) -> Any:
            opened.append(engine)
            return _stub_probe_workspace()

    factory = StubFactory()
    payloads: list[dict[str, Any]] = [
        {
            "operation": "write",
            "engine": "stub",
            "view": GraphView.empty(),
            "query": "RETURN 1",
            "params": {},
        },
        {
            "operation": "read",
            "engine": "stub",
            "view": GraphView.empty(),
            "families": (),
        },
    ]
    for payload in payloads:
        input_path = tmp_path / f"{payload['operation']}.pkl"
        output_path = tmp_path / f"{payload['operation']}-out.pkl"
        input_path.write_bytes(pickle.dumps(payload))
        memory_probe.run_probe_child(factory, input_path, output_path)
        report = pickle.loads(output_path.read_bytes())
        assert report["memory_probe_error"] is None
    assert opened == ["stub", "stub"]


def test_memory_probe_child_cli_selects_workspace_factory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child composition root injects the concrete factory itself."""
    import pickle

    import cerberus_bench.reflex.adapters.evaluation.factory as eval_factory_module
    from cerberus_bench.reflex.cli import memory_probe_child

    opened: list[str] = []

    class StubFactory:
        def open(self, engine: str, config: Any = None) -> Any:
            opened.append(engine)
            return _stub_probe_workspace()

    monkeypatch.setattr(eval_factory_module, "DefaultWorkspaceFactory", StubFactory)
    input_path = tmp_path / "input.pkl"
    output_path = tmp_path / "output.pkl"
    payload: dict[str, Any] = {
        "operation": "write",
        "engine": "stub",
        "view": GraphView.empty(),
        "query": "RETURN 1",
        "params": {},
    }
    input_path.write_bytes(pickle.dumps(payload))
    assert memory_probe_child.main([str(input_path), str(output_path)]) == 0
    report = pickle.loads(output_path.read_bytes())
    assert report["memory_probe_error"] is None
    assert opened == ["stub"]


def test_reference_and_inheritance_probes_use_workload_identities(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    prefix = root.as_posix()
    caller, first, second, base, child = ((name,) for name in ("caller", "first", "second", "base", "child"))
    definitions = (
        (caller, "Function", "caller", "calls.py"),
        (first, "Function", "handler", "handlers_a.py"),
        (second, "Function", "handler", "handlers_b.py"),
        (base, "Class", "Base", "base.py"),
        (child, "Class", "Child", "child.py"),
    )
    view = GraphView.empty().apply(
        *(UpsertNode(key, frozenset({label}), {
            "path": f"{prefix}/{file}", "name": name, "line_number": 3, "occurrence_index": 0,
        }) for key, label, name, file in definitions),
        UpsertEdge(("reference-a",), "REFERENCES", caller, first, {"line_number": 4}),
        UpsertEdge(("reference-b",), "REFERENCES", caller, second, {"line_number": 4}),
        UpsertEdge(("inheritance",), "INHERITS", child, base, {}),
    )
    families = {family.name: family for family in reflex_read_query_families(root)}
    for engine in ("relate", "ocg"):
        workspace = DefaultWorkspaceFactory().open(engine)
        try:
            workspace.seed(view)
            references = families["reference-lookup"]
            rows = workspace.execute(references.query, references.params).rows
            assert {row["target_path"] for row in rows} == {f"{prefix}/handlers_a.py", f"{prefix}/handlers_b.py"}
            inheritance = families["inheritance-traversal"]
            rows = workspace.execute(inheritance.query, inheritance.params).rows
            assert [(row["base_path"], row["path"]) for row in rows] == [(f"{prefix}/base.py", f"{prefix}/child.py")]
        finally:
            workspace.close()


@pytest.fixture(scope="module")
def rebuilt_view(
    tmp_path_factory: pytest.TempPathFactory, replay_typeshed: None
) -> GraphView:
    temporary = tmp_path_factory.mktemp("workspace-inputs")
    root = FIXTURE.resolve()
    index = make_index(root)
    scip = temporary / "index.scip"
    write_index(scip, index)
    lsp = temporary / "lsp.json"
    lsp.write_text(json.dumps({"functions": {}}), encoding="utf-8")

    def _lsp_factory() -> ScriptedLsp:
        return ScriptedLsp(lsp)

    view, _timings = pipeline.rebuild(
        root,
        index,
        _lsp_factory,
        parallel=False,
    )
    stamped, _revision = pipeline.stamp_revision(view, root)
    return stamped


def test_workspace_factory_rejects_unknown_engines() -> None:
    with pytest.raises(UnsupportedEngineError, match="unsupported"):
        DefaultWorkspaceFactory().open("not-an-engine")


def test_seed_and_snapshot_roundtrip_preserves_parallel_edges(
    rebuilt_view: GraphView,
) -> None:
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
        workspace = DefaultWorkspaceFactory().open(engine)
        try:
            workspace.seed(probe)
            snapshot = workspace.snapshot()
        finally:
            workspace.close()
        assert publish.normalize_view(snapshot) == publish.normalize_view(probe)
        parallel = [edge for edge in snapshot.edges.values() if edge.type == "PARITY_PROBE"]
        assert len(parallel) == 2
        assert all(edge.start == functions[0] and edge.end == functions[1] for edge in parallel)


def test_execute_returns_named_rows_for_a_parameterized_read(
    rebuilt_view: GraphView,
) -> None:
    workspace = DefaultWorkspaceFactory().open("ocg")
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
    seen_params: set[tuple[object, ...]] = set()
    for row in outcome.rows:
        params_val = row["params"]
        assert isinstance(params_val, list)
        seen_params.add(tuple(params_val))
    assert seen_params == {("x",)}


def test_read_parity_report_compares_actual_reflex_query_families(
    rebuilt_view: GraphView, tmp_path: Path
) -> None:
    reference = tmp_path / "reference.rl"
    publish.publish_view(rebuilt_view, reference)
    reference_bytes = reference.read_bytes()

    report = evaluate_read_parity(
        rebuilt_view,
        reflex_read_query_families(FIXTURE.resolve()),
        factory=DefaultWorkspaceFactory(),
    )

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
        relate_entry = families[name]["relate"]
        ocg_entry = families[name]["ocg"]
        assert isinstance(relate_entry, Mapping) and relate_entry["status"] == "pass"
        assert isinstance(ocg_entry, Mapping) and ocg_entry["status"] == "pass"
        assert families[name]["equal"] is True
    for count_name in (
        "caller-lookup",
        "reference-lookup",
        "inheritance-traversal",
        "containment-read",
    ):
        row_count = families[count_name]["row_count"]
        assert isinstance(row_count, int) and row_count > 0
    assert families["reference-lookup"]["vacuous"] is False
    assert families["inheritance-traversal"]["vacuous"] is False
    rels = families["reference-lookup"]["relations"]
    assert isinstance(rels, list)
    assert set(rels) >= {"REFERENCES", "REFERENCES_EXTERNAL"}
    assert families["unwind-parameter-map"]["row_count"] == 2
    edge_probe_relate = families["edge-element-id-lookup"]["relate"]
    edge_probe_ocg = families["edge-element-id-lookup"]["ocg"]
    assert isinstance(edge_probe_relate, Mapping) and edge_probe_relate["status"] == "pass"
    assert isinstance(edge_probe_ocg, Mapping) and edge_probe_ocg["status"] == "error"
    assert "elementid" in str(edge_probe_ocg["diagnostic"]).lower()

    # These are capability findings, not silent parity claims: OCG 0.4.6 has
    # no elementId() and cannot parse Neo4j/Relate's typed-property syntax.
    vc_relate = families["verifier-chunks"]["relate"]
    vc_ocg = families["verifier-chunks"]["ocg"]
    rp_ocg = families["required-property-verification"]["ocg"]
    assert isinstance(vc_relate, Mapping) and vc_relate["status"] == "pass"
    assert isinstance(vc_ocg, Mapping) and vc_ocg["status"] == "error"
    assert "elementid" in str(vc_ocg["diagnostic"]).lower()
    assert isinstance(rp_ocg, Mapping) and rp_ocg["status"] == "error"
    assert families["required-property-verification"]["equal"] is False
    assert report["capability_failures"]["ocg"]


def _portable_query_value(value: object, root_text: str) -> object:
    if isinstance(value, str):
        if "/typeshed/" in value:
            return "<typeshed>/" + value.rsplit("/typeshed/", 1)[1]
        if value == root_text:
            return "<root>"
        if value.startswith(root_text + "/"):
            return "<root>/" + value[len(root_text) + 1 :]
        return value
    if isinstance(value, dict):
        return {str(_portable_query_value(k, root_text)): _portable_query_value(v, root_text) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_portable_query_value(v, root_text) for v in value]
    return value


def test_workspace_query_outputs_match_saved_baseline(
    rebuilt_view: GraphView,
) -> None:
    workload = (
        Path(__file__).parent
        / "fixtures"
        / "reflex_comparison_workload"
        / "workspace-queries.normalized.json"
    )
    baseline = json.loads(workload.read_text(encoding="utf-8"))
    root_text = FIXTURE.resolve().as_posix()
    families = reflex_read_query_families(FIXTURE.resolve())

    for engine in ("relate", "ocg"):
        workspace = DefaultWorkspaceFactory().open(engine)
        try:
            workspace.seed(rebuilt_view)
            for family in families:
                outcome = workspace.execute(family.query, family.params, access="read")
                expected = baseline["families"][family.name][engine]
                if outcome.diagnostic is not None:
                    assert expected["status"] == "error", (engine, family.name)
                    assert expected["rows"] is None
                    continue
                assert expected["status"] == "pass", (engine, family.name)
                rows = _portable_query_value(
                    canonical_rows(
                        outcome.rows, unordered_columns=family.unordered_columns
                    ),
                    root_text,
                )
                assert json.loads(json.dumps(rows)) == expected["rows"], (
                    engine,
                    family.name,
                )
            probe = edge_lookup_probe(workspace, engine)
            expected = baseline["families"][EDGE_LOOKUP_FAMILY][engine]
            if probe.diagnostic is not None:
                assert expected["status"] == "error"
                assert expected["rows"] is None
            else:
                assert expected["status"] == "pass"
                rows = _portable_query_value(canonical_rows(probe.rows), root_text)
                assert json.loads(json.dumps(rows)) == expected["rows"], (
                    engine,
                    EDGE_LOOKUP_FAMILY,
                )
        finally:
            workspace.close()


def test_variable_length_inheritance_semantics_are_nonvacuous() -> None:
    from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
    from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
    from cerberus_bench.reflex.model.graph.records import Node, symbol_key

    path = FIXTURE.resolve().joinpath("beta.py").as_posix()
    def class_node(
        name: str, line: int
    ) -> tuple[NodeKey, frozenset[str], dict[str, Any]]:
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
        workspace = DefaultWorkspaceFactory().open(engine)
        try:
            workspace.seed(view)
            outcome = workspace.execute(query, {"path": path, "line": 8}, access="read")
        finally:
            workspace.close()
        assert outcome.diagnostic is None
        outcomes.append(outcome.rows)
    assert canonical_rows(outcomes[0]) == canonical_rows(outcomes[1])
    assert {row["line"] for row in outcomes[1]} == {20, 24}


def test_canonical_row_comparison_excludes_ocg_engine_ids(
    rebuilt_view: GraphView,
) -> None:
    workspace = DefaultWorkspaceFactory().open("ocg")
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
    from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
    from cerberus_bench.reflex.model.graph.records import Edge, Node, symbol_key

    path = FIXTURE.resolve().joinpath("beta.py").as_posix()
    first = symbol_key("Function", "first", path, 1, 1)
    second = symbol_key("Function", "second", path, 2, 1)
    props: dict[str, Any] = {
        "name": "first",
        "path": path,
        "line_number": 1,
        "occurrence_index": 1,
        "optional": None,
    }
    second_props = {**props, "name": "second", "line_number": 2}
    edge_props: dict[str, Any] = {"line_number": 3, "optional": None}
    labels = frozenset({"Function"})
    view = GraphView.from_records(
        {first: Node(labels, props), second: Node(labels, second_props)},
        {
            ("CALLS", first, second, 3, 4, "null-probe"): Edge(
                "CALLS", first, second, edge_props
            )
        },
    )
    outcomes = []
    for engine in ("relate", "ocg"):
        workspace = DefaultWorkspaceFactory().open(engine)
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
    out_node_props = row["node_props"]
    out_edge_props = row["edge_props"]
    assert isinstance(out_node_props, Mapping) and isinstance(out_edge_props, Mapping)
    assert "optional" not in out_node_props
    assert "optional" not in out_edge_props
