"""Treeloom analyzer capture, replay, binding, and evidence application."""

from __future__ import annotations

from collections.abc import Mapping
import json
from dataclasses import replace
from pathlib import Path

import pytest

from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex.adapters.analyzers.treeloom import TreeloomAdapter
from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.evidence.analyzers import (
    apply_analyzer_evidence,
    bind_analyzer_evidence,
    indexed_source_snapshot,
    materialized_claim_id,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
from cerberus_bench.reflex.model.evidence import (
    AnalyzerArtifact,
    EvidenceBatch,
    EvidenceClaim,
)
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from cerberus_bench.reflex.model.graph.records import Node, NodeKey, file_key, repo_key, symbol_key
from cerberus_bench.reflex.model.scip.index import ScipDocument
from cerberus_bench.reflex.ports.analyzers import AnalyzerRequest, SourceSnapshot
from cerberus_bench.reflex.adapters.relate.publish import normalize_view, publish_view
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE as PILOT_FIXTURE, make_index

FIXTURE = Path(__file__).parent / "fixtures" / "reflex_analyzer"
FLOW = FIXTURE / "flow.py"


def snapshot() -> SourceSnapshot:
    return SourceSnapshot.from_root(FIXTURE, project="reflex-analyzer-fixture")


def request() -> AnalyzerRequest:
    return AnalyzerRequest(
        snapshot=snapshot(),
        capabilities=("call-candidates", "control-flow", "def-use"),
        producer_config={"layers": ("cfg", "calls", "dfg")},
        execution_budget_seconds=10.0,
    )


def function_rows() -> list[tuple[str, int]]:
    rows = []
    for index, line in enumerate(FLOW.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("def "):
            rows.append((stripped.removeprefix("def ").split("(", 1)[0], index))
    return rows


def base_view() -> tuple[GraphView, str]:
    root = FIXTURE.resolve()
    source = snapshot()
    nodes: dict[NodeKey, Node] = {
        repo_key(root.as_posix()): Node(
            frozenset({"Repository"}),
            {"path": root.as_posix(), "name": root.name, "is_dependency": False},
        )
    }
    ops: list[UpsertNode | UpsertEdge] = []
    for item in source.files:
        absolute = (root / item.path).as_posix()
        key = file_key(absolute)
        nodes[key] = Node(
            frozenset({"File"}),
            {
                "path": absolute,
                "name": Path(item.path).name,
                "relative_path": item.path,
                "language": "python",
                "is_dependency": False,
            },
        )
    def _fn_row_key(item: tuple[str, int]) -> tuple[int, str]:
        return (item[1], item[0])

    rows = sorted(function_rows(), key=_fn_row_key)
    rel = "flow.py"
    absolute = (root / rel).as_posix()
    function_keys: dict[tuple[str, int], NodeKey] = {}
    for occ, (name, line) in enumerate(rows, start=1):
        key = symbol_key("Function", name, absolute, line, occ)
        function_keys[(name, line)] = key
        ops.append(
            UpsertNode(
                key,
                frozenset({"Function"}),
                {
                    "name": name,
                    "path": absolute,
                    "relative_path": rel,
                    "line_number": line,
                    "end_line": line + 1,
                    "occurrence_index": occ,
                    "lang": "python",
                    "is_dependency": False,
                },
            )
        )
    ops.append(
        UpsertEdge(
            ("CALLS", function_keys[("outer", 5)], function_keys[("helper", 1)], 10, 11, "fixture"),
            "CALLS",
            function_keys[("outer", 5)],
            function_keys[("helper", 1)],
            {"line_number": 10, "call_col": 11, "source": "fixture"},
        )
    )
    fingerprint = source.source_fingerprint
    revision = "test-revision-" + fingerprint[:16]
    ops.append(
        UpsertNode(
            ("ReflexRevision", revision),
            frozenset({"ReflexRevision"}),
            {
                "revision": revision,
                "root": root.as_posix(),
                "source_fingerprint": fingerprint,
                "runtime_status": "pending",
            },
        )
    )
    return GraphView.from_records(nodes, {}).apply(*ops), revision


def claim(
    batch: EvidenceBatch, relation: str, detail: str | None = None
) -> EvidenceClaim:
    return next(
        claim
        for claim in batch.claims
        if claim.relation == relation and (detail is None or claim.detail == detail)
    )


def test_capture_is_source_bound_portable_and_reports_partial_coverage() -> None:
    artifact = TreeloomAdapter().capture(request())

    assert artifact.analyzer == "treeloom"
    assert artifact.analyzer_version == "0.9.0"
    assert artifact.source_fingerprint == snapshot().source_fingerprint
    assert artifact.outcome == "partial"
    assert artifact.coverage["attempted"] == ["bad.py", "flow.py"]
    assert artifact.coverage["analyzed"] == ["flow.py"]
    assert artifact.coverage["failed"] == ["bad.py"]
    assert artifact.coverage["skipped"] == []
    assert artifact.environment_fingerprint != artifact.config_fingerprint
    assert artifact.raw_payload_digest
    serialized = json.dumps(artifact.raw_payload, sort_keys=True)
    assert str(FIXTURE.resolve()) not in serialized
    assert "flow.py" in serialized


def test_saved_artifact_replays_without_treeloom_and_projects_source_spans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = TreeloomAdapter()
    artifact = adapter.capture(request())
    replay = type(artifact).from_dict(json.loads(json.dumps(artifact.to_dict())))

    def explode(*args: object, **kwargs: object) -> None:  # pragma: no cover - must never be called
        raise AssertionError("replay invoked upstream Treeloom")

    monkeypatch.setattr("treeloom.CPGBuilder", explode)
    batch = adapter.normalize(replay, snapshot())
    assert adapter.normalize(artifact, snapshot()).canonical() == batch.canonical()

    kinds = {item.relation for item in batch.claims}
    assert {"CALL_CANDIDATE", "CONTROL_FLOW", "DEF_USE"} <= kinds
    assert claim(batch, "CONTROL_FLOW", "branches_to")
    assert tuple(item.id for item in batch.claims) == tuple(sorted(item.id for item in batch.claims))

    multiline_call = next(
        endpoint
        for endpoint in batch.endpoints
        if endpoint.kind == "call" and endpoint.name == "helper" and endpoint.span and endpoint.span.end_line == 12
    )
    assert multiline_call.span is not None
    assert multiline_call.span.start_line == 10
    assert multiline_call.span.end_byte is not None and multiline_call.span.start_byte is not None
    assert multiline_call.span.end_byte > multiline_call.span.start_byte

    source_bytes = FLOW.read_bytes()
    variable = next(endpoint for endpoint in batch.endpoints if endpoint.kind == "variable" and endpoint.name == "xé")
    assert variable.span is not None
    assert variable.span.start_byte is not None and variable.span.end_byte is not None
    assert source_bytes[variable.span.start_byte : variable.span.end_byte] == "xé".encode()
    outer = next(endpoint for endpoint in batch.endpoints if endpoint.kind == "function" and endpoint.name == "outer")
    assert variable.owner == outer.id
    assert batch.diagnostics["missing_positions"] == 0
    assert batch.coverage["analyzed"] == ["flow.py"]


def test_normalization_is_independent_of_vendor_iteration_order() -> None:
    adapter = TreeloomAdapter()
    artifact = adapter.capture(request())
    reordered = json.loads(json.dumps(artifact.to_dict()))
    reordered["raw_payload"]["nodes"] = list(reversed(reordered["raw_payload"]["nodes"]))
    reordered["raw_payload"]["edges"] = list(reversed(reordered["raw_payload"]["edges"]))
    first = adapter.normalize(artifact, snapshot()).canonical()
    second = adapter.normalize(type(artifact).from_dict(reordered), snapshot()).canonical()
    assert first == second


def test_bind_evidence_matches_declarations_and_preserves_unresolved_and_ambiguous() -> None:
    adapter = TreeloomAdapter()
    batch = adapter.normalize(adapter.capture(request()), snapshot())
    view, revision = base_view()

    bound = bind_analyzer_evidence(view, revision, snapshot(), batch)

    endpoints = {endpoint.id: endpoint for endpoint in batch.endpoints}
    helper = next(item for item in endpoints.values() if item.kind == "function" and item.name == "helper")
    call = next(item for item in endpoints.values() if item.kind == "call")
    assert bound.bindings[helper.id].status == "matched"
    assert bound.bindings[helper.id].node_key is not None
    assert bound.bindings[call.id].status == "unresolved"

    same = next(item for item in endpoints.values() if item.kind == "function" and item.name == "same")
    imprecise = replace(same, id="treeloom:imprecise-same", span=None)
    rebound_batch = replace(batch, endpoints=tuple(list(batch.endpoints) + [imprecise]))
    rebound = bind_analyzer_evidence(view, revision, snapshot(), rebound_batch)
    assert rebound.bindings[imprecise.id].status == "ambiguous"
    assert len(rebound.bindings[imprecise.id].candidates) == 2

    wrong = replace(snapshot(), source_fingerprint="wrong")
    with pytest.raises(ValueError, match="source fingerprint"):
        bind_analyzer_evidence(view, revision, wrong, batch)
    with pytest.raises(ValueError, match="revision"):
        bind_analyzer_evidence(view, "other-revision", snapshot(), batch)


def test_apply_evidence_is_idempotent_and_preserves_base_facts() -> None:
    adapter = TreeloomAdapter()
    batch = adapter.normalize(adapter.capture(request()), snapshot())
    view, revision = base_view()
    before_edges = {
        key: edge for key, edge in view.edges().items() if not edge.type.startswith("EVIDENCE")
    }
    bound = bind_analyzer_evidence(view, revision, snapshot(), batch)

    enriched = apply_analyzer_evidence(view, revision, bound)
    twice = apply_analyzer_evidence(
        enriched, revision, bind_analyzer_evidence(enriched, revision, snapshot(), batch)
    )

    assert normalize_view(twice) == normalize_view(enriched)
    assert before_edges
    for key, edge in before_edges.items():
        assert enriched.edges()[key] == edge
    evidence_nodes = [node for node in enriched.nodes().values() if "ReflexEvidence" in node.labels]
    assert evidence_nodes
    assert all(node.props["producer"] == "treeloom" for node in evidence_nodes)
    assert all(node.props["revision"] == revision for node in evidence_nodes)
    assert not any("broken" in str(node.props.get("name", "")) for node in enriched.nodes().values())
    endpoint_edges = [edge for edge in enriched.edges().values() if edge.type == "EVIDENCE_ENDPOINT"]
    assert endpoint_edges
    assert {edge.props["role"] for edge in endpoint_edges} >= {"subject", "object", "owner"}

    payload = json.loads(str(evidence_nodes[0].props["payload"]))
    assert payload["raw_ref"]
    explanations = [
        node
        for node in evidence_nodes
        if node.props["relation"] == "DEF_USE" and "xé" in str(node.props["payload"])
    ]
    assert explanations


def test_bind_evidence_accepts_a_real_pipeline_stamped_revision(tmp_path: Path) -> None:
    """The operator path must not depend on a hand-built revision node."""
    root = tmp_path / "source"
    root.mkdir()
    for source in PILOT_FIXTURE.glob("*.py"):
        (root / source.name).write_bytes(source.read_bytes())
    (root / "test_indexed.py").write_text("def test_example():\n    return True\n", encoding="utf-8")
    (root / "generated.py").write_text("# Excluded by SCIP\n", encoding="utf-8")
    scip = tmp_path / "index.scip"
    index = make_index(root)
    index = replace(
        index,
        documents=index.documents
        + (ScipDocument(relative_path="test_indexed.py"),),
    )
    write_index(scip, index)
    lsp = tmp_path / "lsp.json"
    lsp.write_text(json.dumps({"functions": {}}), encoding="utf-8")

    def _lsp_factory() -> ScriptedLsp:
        return ScriptedLsp(lsp)

    rebuilt, _timings = pipeline.rebuild(
        root,
        index,
        _lsp_factory,
        parallel=False,
    )
    stamped, revision = pipeline.stamp_revision(rebuilt, root)
    pilot_snapshot = indexed_source_snapshot(stamped, project="reflex-pilot-local")
    assert {file.path for file in pilot_snapshot.files} == {"alpha.py", "beta.py", "gamma.py", "test_indexed.py"}
    pilot_request = AnalyzerRequest(
        snapshot=pilot_snapshot,
        capabilities=("call-candidates", "control-flow", "def-use"),
        execution_budget_seconds=10.0,
    )

    adapter = TreeloomAdapter()
    artifact = adapter.capture(pilot_request)
    batch = adapter.normalize(artifact, pilot_snapshot)
    bound = bind_analyzer_evidence(stamped, revision, pilot_snapshot, batch)
    enriched = apply_analyzer_evidence(stamped, revision, bound)

    assert bound.revision == revision
    assert any("ReflexEvidence" in node.labels for node in enriched.nodes().values())


def test_binding_retains_artifact_source_and_revision_provenance() -> None:
    adapter = TreeloomAdapter()
    view, revision = base_view()
    artifact = replace(adapter.capture(request()), base_revision=revision)
    batch = adapter.normalize(artifact, snapshot())

    assert batch.source_fingerprint == artifact.source_fingerprint
    assert batch.base_revision == revision
    assert bind_analyzer_evidence(view, revision, snapshot(), batch).revision == revision
    with pytest.raises(ValueError, match="artifact source fingerprint"):
        bind_analyzer_evidence(view, revision, snapshot(), replace(batch, source_fingerprint="wrong"))
    with pytest.raises(ValueError, match="artifact base revision"):
        bind_analyzer_evidence(
            view,
            revision,
            snapshot(),
            replace(batch, base_revision="expected-revision"),
        )


def test_published_evidence_query_explains_def_use_and_projection_is_measured(tmp_path: Path) -> None:
    adapter = TreeloomAdapter()
    batch = adapter.normalize(adapter.capture(request()), snapshot())

    projection_seconds = batch.measurements["projection_seconds"]
    assert isinstance(projection_seconds, (int, float)) and projection_seconds >= 0
    added_facts = batch.measurements["added_facts"]
    assert isinstance(added_facts, Mapping)
    assert added_facts["total"] == len(batch.claims)
    by_relation = added_facts["by_relation"]
    by_granularity = added_facts["by_granularity"]
    assert isinstance(by_relation, Mapping) and by_relation["DEF_USE"] > 0
    assert isinstance(by_granularity, Mapping) and by_granularity["statement"] > 0

    view, revision = base_view()
    bound = bind_analyzer_evidence(view, revision, snapshot(), batch)
    enriched = apply_analyzer_evidence(view, revision, bound)
    target = tmp_path / "enriched.rl"
    publish_view(enriched, target)

    with RelateDriver.connect(target) as db:
        rows = [
            dict(row)
            for row in db.execute(
                """
                MATCH (e:ReflexEvidence)-[r:EVIDENCE_ENDPOINT]->(f:Function)
                WHERE e.producer = $producer AND e.relation = $relation
                RETURN e.id AS evidence_id, e.granularity AS granularity,
                       e.payload AS payload, r.role AS role, f.name AS function_name
                """,
                {"producer": "treeloom", "relation": "DEF_USE"},
            )
        ]

    assert rows
    local_use = next(row for row in rows if "xé" in row["payload"])
    payload = json.loads(local_use["payload"])
    assert local_use["role"] == "owner"
    assert local_use["function_name"] == "outer"
    assert payload["endpoints"]["subject"]["span"]["path"] == "flow.py"
    assert payload["endpoints"]["object"]["span"]["path"] == "flow.py"
    assert payload["endpoints"]["subject"]["binding"]["status"] == "unresolved"
    assert all(row["evidence_id"].startswith("treeloom:def_use:") for row in rows)


def test_frozen_golden_replay_and_materialization_parity() -> None:
    golden = json.loads((FIXTURE / "golden_replay.json").read_text(encoding="utf-8"))
    snap = snapshot()
    assert snap.source_fingerprint == golden["source_fingerprint"]

    artifact = AnalyzerArtifact.from_dict(golden["artifact"])
    assert artifact.artifact_id == golden["artifact"]["artifact_id"]

    batch = TreeloomAdapter().normalize(artifact, snap)
    assert [c.id for c in batch.claims] == golden["claim_ids"]

    view, revision = base_view()
    assert [materialized_claim_id(c, revision) for c in batch.claims] == golden["materialized_claim_ids"]
    bound = bind_analyzer_evidence(view, revision, snap, batch)
    enriched = apply_analyzer_evidence(view, revision, bound)

    root_posix = FIXTURE.resolve().as_posix()

    def _norm(value: object) -> object:
        if isinstance(value, str):
            return value.replace(root_posix, "<FIXTURE_ROOT>")
        if isinstance(value, (list, tuple)):
            return [_norm(item) for item in value]
        if isinstance(value, dict):
            return {k: _norm(v) for k, v in value.items()}
        return value

    def _norm_props(props: Mapping[str, object]) -> dict[str, object]:
        return {k: _norm(v) for k, v in props.items()}

    actual_nodes = sorted(
        [
            [_norm(list(k)), sorted(n.labels), _norm_props(n.props)]
            for k, n in enriched.nodes().items()
            if "ReflexEvidence" in n.labels
        ],
        key=lambda row: str(row[0]),
    )
    actual_edge_rows: list[tuple[object, object, str, dict[str, object]]] = [
        (_norm(list(e.start)), _norm(list(e.end)), e.type, _norm_props(e.props))
        for e in enriched.edges().values()
        if e.type == "EVIDENCE_ENDPOINT"
    ]
    actual_edges = [
        [start, end, kind, props]
        for start, end, kind, props in sorted(
            actual_edge_rows,
            key=lambda row: (
                str(row[0]),
                str(row[1]),
                row[2],
                str(row[3].get("role", "")),
                str(row[3].get("owner_endpoint", "")),
            ),
        )
    ]
    golden_nodes = sorted(golden["evidence_nodes"], key=lambda row: str(row[0]))
    golden_edges = sorted(
        golden["evidence_edges"],
        key=lambda row: (
            str(row[0]),
            str(row[1]),
            str(row[2]),
            str(row[3].get("role", "")),
            str(row[3].get("owner_endpoint", "")),
        ),
    )
    assert actual_nodes == golden_nodes
    assert actual_edges == golden_edges


def test_from_paths_and_indexed_source_snapshot_preserve_include_tests_and_policy(
    tmp_path: Path,
) -> None:
    root = tmp_path / "src"
    root.mkdir()
    a_py = root / "alpha.py"
    a_py.write_text("x = 1\n", encoding="utf-8")
    t_py = root / "test_alpha.py"
    t_py.write_text("def test_alpha(): pass\n", encoding="utf-8")

    # include_tests=None derives True from test_*.py, False when absent.
    assert SourceSnapshot.from_paths("p", [("alpha.py", a_py)]).include_tests is False
    assert SourceSnapshot.from_paths("p", [("alpha.py", a_py), ("test_alpha.py", t_py)]).include_tests is True
    assert SourceSnapshot.from_paths(
        "p", [("alpha.py", a_py), ("test_alpha.py", t_py)], include_tests=False
    ).include_tests is False

    view = GraphView.from_records(
        {
            file_key(a_py.as_posix()): Node(
                frozenset({"File"}),
                {"path": a_py.as_posix(), "relative_path": "alpha.py"},
            ),
            file_key(t_py.as_posix()): Node(
                frozenset({"File"}),
                {"path": t_py.as_posix(), "relative_path": "test_alpha.py"},
            ),
        },
        {},
    )
    indexed = indexed_source_snapshot(view, project="p")
    assert {item.path for item in indexed.files} == {"alpha.py", "test_alpha.py"}
    assert indexed.include_tests is True
    assert indexed.file_selection_policy == "indexed-python-files"
    assert indexed.root_diagnostic is None
