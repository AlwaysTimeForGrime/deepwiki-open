"""Slice 16: hardened evidence ingestion and runtime capture."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any, cast, override

import pytest

from cerberus_bench.reflex import annotate, runtime_sig
from cerberus_bench.reflex.adapters.runtime import worker as worker_module
from cerberus_bench.reflex.adapters.runtime import resolve_signatures
from cerberus_bench.reflex.adapters.runtime.probe import RuntimeProbeAdapter
from cerberus_bench.reflex.app.evidence.analyzers import (
    apply_analyzer_evidence,
    bind_analyzer_evidence,
)
from cerberus_bench.reflex.model.evidence import (
    EndpointBinding,
    EndpointBindingStatus,
    EndpointRef,
    EvidenceBatch,
    EvidenceClaim,
    SourceSpan,
)
from cerberus_bench.reflex.app.evidence.validate import (
    AbstainProposal,
    RecommendProposal,
    validate_proposal_artifact,
)
from cerberus_bench.reflex.app.evidence import (
    apply_proposal,
    apply_signatures,
    apply_trace,
    capture_artifact,
    revision_of,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.cli import capture as capture_cli
from cerberus_bench.reflex.model.graph.changes import DeleteNode, UpsertNode, UpsertEdge
from cerberus_bench.reflex.model.graph.records import NodeKey
from cerberus_bench.reflex.model.graph.revision import GraphRevision
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot, SnapshotTarget
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.ports.graph.store import UnstampedSnapshotError
from test_reflex_evidence_gate import REVISION, _publish, _row, _snapshot_view
from test_reflex_treeloom import base_view, snapshot


def _good_row(root: Path, **overrides: object) -> dict[str, object]:
    return _row(root, **overrides)


def _trace(rows: object, **extra: object) -> dict[str, Any]:
    return {"revision": REVISION, "rows": rows, **extra}


# -- envelope and row validation -------------------------------------------


def test_trace_rejects_malformed_envelopes_and_rows(tmp_path: Path) -> None:
    view, root = _snapshot_view(tmp_path)
    good = _good_row(root)
    bad_artifacts: list[Any] = [
        [],
        "rows",
        {"revision": REVISION},
        _trace( "not-a-list"),
        _trace( ["not-a-row"]),
        _trace( [good | {"hits": None}]),
        _trace( [good | {"caller_line": "7"}]),
        _trace( [good | {"callee_name": 4}]),
        _trace( [good | {"call_col": "11"}]),
        _trace( [good | {"hits": 1.5}]),
        _trace( [good | {"hits": True}]),
        _trace( [good], exit_code="0"),
        _trace( [good], workload="pytest"),
        {k: v for k, v in good.items() if k != "call_line"} | {"rows": None},
    ]
    for artifact in bad_artifacts:
        with pytest.raises(ValueError, match="invalid evidence artifact"):
            apply_trace(view, artifact)
    missing_key_row = {k: v for k, v in good.items() if k != "call_line"}
    with pytest.raises(ValueError, match="missing keys"):
        apply_trace(view, _trace( [missing_key_row]))


def test_trace_accepts_null_call_coords_as_unresolved(tmp_path: Path) -> None:
    view, root = _snapshot_view(tmp_path)
    row = _good_row(root, call_line=None, call_col=None)
    enriched = apply_trace(view, _trace( [row]))
    _, revision = revision_of(enriched)
    assert revision.props["runtime_status"] == "unresolved"
    evidence = next(
        node
        for node in enriched.nodes().values()
        if "ReflexEvidence" in node.labels
    )
    assert evidence.props["unresolved_count"] == 1
    assert not any(e.type == "CALLS_RUNTIME" for e in enriched.edges().values())


def test_failed_trace_application_leaves_target_untouched(tmp_path: Path) -> None:
    view, root = _snapshot_view(tmp_path)
    store, base, _ref = _publish(tmp_path, view)
    target = tmp_path / "existing.rl"
    store.publish(GraphSnapshot.from_graph(view), SnapshotTarget(target))
    before = target.read_bytes()
    bad = tmp_path / "bad-trace.json"
    bad.write_text(
        json.dumps({"revision": REVISION, "rows": [{"caller_path": 1}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid evidence artifact"):
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(target),
                "--trace",
                str(bad),
            ],
            graph_store=store,
        )
    assert target.read_bytes() == before


# -- proposal envelope, citations, and endpoint labels ----------------------


def _recommendation(root: Path, **proposal_overrides: object) -> dict[str, Any]:
    proposal: dict[str, Any] = {
        "verdict": "RECOMMEND",
        "subject": "caller_one",
        "object": "helper",
        "predicate": "MAY_CALL",
        "evidence": ["ev:1"],
        "counterevidence": [],
        "context": [],
    }
    proposal.update(proposal_overrides)
    return {
        "revision": REVISION,
        "evidence": {"ev:1": {"path": (root / "alpha.py").as_posix(), "line": 8}},
        "proposal": proposal,
    }


def test_proposal_rejects_malformed_envelopes_and_citations(tmp_path: Path) -> None:
    view, root = _snapshot_view(tmp_path)
    bad: list[Any] = [
        [],
        {"revision": REVISION},
        {"revision": REVISION, "proposal": "RECOMMEND"},
        {"revision": REVISION, "evidence": ["ev:1"], "proposal": {"verdict": "RECOMMEND"}},
        {"revision": REVISION, "evidence": "ev:1", "proposal": _recommendation(root)["proposal"]},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"evidence": "ev:1"}},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"counterevidence": {"ev:1": True}}},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"context": "ev:1"}},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"evidence": [1]}},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"predicate": ""}},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"subject": 7}},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"subject": ["a", None]}},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"object": [["nested"]]}},
        _recommendation(root) | {"proposal": _recommendation(root)["proposal"] | {"verdict": "MAYBE"}},
        # Falsy non-null proposals are malformed, not abstentions.
        _recommendation(root) | {"proposal": False},
        _recommendation(root) | {"proposal": 0},
        _recommendation(root) | {"proposal": []},
        _recommendation(root) | {"proposal": {}},
    ]
    for artifact in bad:
        with pytest.raises(ValueError, match="invalid evidence artifact"):
            apply_proposal(view, artifact)


def test_proposal_null_and_abstain_verdict_leave_graph_untouched(tmp_path: Path) -> None:
    view, root = _snapshot_view(tmp_path)
    abstentions: list[dict[str, Any]] = [
        {"revision": REVISION, "proposal": None},
        {"revision": REVISION, "proposal": {"verdict": "ABSTAIN"}},
    ]
    for artifact in abstentions:
        assert isinstance(validate_proposal_artifact(artifact), AbstainProposal)
        assert apply_proposal(view, artifact) is view
    rec = _recommendation(root)
    validated = validate_proposal_artifact(rec)
    assert isinstance(validated, RecommendProposal)
    assert validated.predicate == "MAY_CALL"


def test_proposal_rejects_disallowed_endpoint_labels(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path)
    for field in ("subject", "object"):
        artifact = _recommendation(_root, **{field: ["ReflexRevision", REVISION]})
        with pytest.raises(ValueError, match="disallowed labels"):
            apply_proposal(view, artifact)
    # A name that resolves to no node still fails on ambiguity/existence.
    artifact = _recommendation(_root, subject="no_such_function")
    with pytest.raises(ValueError, match="matches 0 graph nodes"):
        apply_proposal(view, artifact)


def test_proposal_node_key_endpoint_still_applies(tmp_path: Path) -> None:
    view, root = _snapshot_view(tmp_path)
    caller = next(
        key
        for key, node in view.nodes().items()
        if "Function" in node.labels and node.props["name"] == "caller_one"
    )
    callee = next(
        key
        for key, node in view.nodes().items()
        if "Function" in node.labels and node.props["name"] == "helper"
    )
    artifact = _recommendation(
        root, subject=list(caller), object=list(callee)
    )
    applied = apply_proposal(view, artifact)
    assert any(e.type == "INFERRED_RELATIONSHIP" for e in applied.edges().values())


# -- signature envelope, cleared props, posonly fallback --------------------


def _signature_artifact(props: dict[str, object], **extra: object) -> dict[str, Any]:
    return {"revision": REVISION, "signatures": {"pkg.callable": props}, **extra}


def test_signatures_reject_malformed_envelopes(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path)
    bad_artifacts: list[Any] = [
        [],
        {"revision": REVISION},
        {"revision": REVISION, "signatures": "pkg.callable"},
        {"revision": REVISION, "signatures": {"pkg.callable": "ok"}},
        {"revision": REVISION, "signatures": {4: {"runtime_status": "ok"}}},
    ]
    for artifact in bad_artifacts:
        with pytest.raises(ValueError, match="invalid evidence artifact"):
            apply_signatures(view, artifact)


def test_cleared_signature_props_stay_cleared_across_publish_and_reopen(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path, with_external=True)
    full: dict[str, object] = {
        "runtime_params": ["x"],
        "runtime_arity": 1,
        "runtime_status": "ok",
        "runtime_return_type": "int",
        "runtime_param_types": json.dumps({"x": "int"}),
        "runtime_sig": "(x)",
    }
    signed = apply_signatures(view, _signature_artifact(full))
    node = next(
        n for n in signed.nodes().values() if n.props.get("qualified_name") == "pkg.callable"
    )
    assert node.props["runtime_return_type"] == "int"

    # A later capture that cannot resolve hints must clear, not null, them.
    resigned = apply_signatures(
        signed, _signature_artifact({"runtime_status": "unresolved"})
    )
    node = next(
        n for n in resigned.nodes().values() if n.props.get("qualified_name") == "pkg.callable"
    )
    assert node.props["runtime_status"] == "unresolved"
    for prop in ("runtime_arity", "runtime_return_type", "runtime_param_types", "runtime_sig"):
        assert prop not in node.props

    store = RelateStore()
    target = tmp_path / "resigned.rl"
    store.publish(GraphSnapshot.from_graph(resigned), SnapshotTarget(target))
    opened = store.open(store.reference_for_path(target))
    node = next(
        n for n in opened.nodes().values() if n.props.get("qualified_name") == "pkg.callable"
    )
    assert node.props["runtime_status"] == "unresolved"
    for prop in ("runtime_arity", "runtime_return_type", "runtime_param_types", "runtime_sig"):
        assert prop not in node.props
    evidence = [
        n for n in opened.nodes().values() if "ReflexEvidence" in n.labels
    ]
    assert len(evidence) == 2
    assert {n.props["kind"] for n in evidence} == {"signatures"}


def _call_edge(
    view: GraphView, callee_key: NodeKey, *, arg_count: int, kw_names: list[str]
) -> UpsertEdge:
    caller = next(
        key for key, node in view.nodes().items() if "Function" in node.labels
    )
    return UpsertEdge(
        ("CALLS_EXTERNAL", caller, callee_key, 0),
        "CALLS_EXTERNAL",
        caller,
        callee_key,
        {
            "arg_count": arg_count,
            "kw_names": kw_names,
            "star_args": False,
            "line_number": 8,
            "call_col": 4,
            "source": "fixture",
        },
    )


def _posonly_artifact() -> dict[str, Any]:
    # No runtime_sig_spec: the flat-prop fallback must honor runtime_posonly.
    return _signature_artifact(
        {
            "runtime_params": ["a", "b"],
            "runtime_arity": 2,
            "runtime_n_defaults": 0,
            "runtime_kwonly": [],
            "runtime_kwonly_required": [],
            "runtime_vararg": False,
            "runtime_varkw": False,
            "runtime_posonly": 1,
            "runtime_status": "ok",
        }
    )


def test_runtime_posonly_parameters_classify_keyword_in_arity_fallback(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path, with_external=True)
    callee = ("ExternalFunction", "pkg.callable")
    keyword_view = view.apply(_call_edge(view, callee, arg_count=1, kw_names=["a"]))
    enriched = apply_signatures(keyword_view, _posonly_artifact())
    edge = next(e for e in enriched.edges().values() if e.type == "CALLS_EXTERNAL")
    assert edge.props["arity_check"] == "KEYWORD"

    ok_view = view.apply(_call_edge(view, callee, arg_count=0, kw_names=["b"]))
    # ``b`` is positional-or-keyword but ``a`` is still unfilled: the flat
    # heuristic reports the missing positional as POSITIONAL.
    ok = apply_signatures(ok_view, _posonly_artifact())
    edge = next(e for e in ok.edges().values() if e.type == "CALLS_EXTERNAL")
    assert edge.props["arity_check"] == "POSITIONAL"


def test_static_posonly_still_yields_unverifiable(tmp_path: Path) -> None:
    from cerberus_bench.reflex.app.evidence import audit_arity

    view, _root = _snapshot_view(tmp_path, with_external=True)
    callee = ("ExternalFunction", "pkg.callable")
    edge_view = view.apply(
        _call_edge(view, callee, arg_count=1, kw_names=["a"]),
        UpsertNode(callee, frozenset({"ExternalFunction"}), {"posonly": 1}),
    )
    audited = audit_arity(edge_view)
    edge = next(e for e in audited.edges().values() if e.type == "CALLS_EXTERNAL")
    assert edge.props["arity_check"] == "UNVERIFIABLE"


# -- signature worker completeness ------------------------------------------


def _completed(
    stdout: str, returncode: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _patch_worker(
    monkeypatch: pytest.MonkeyPatch, completed: subprocess.CompletedProcess[str]
) -> None:
    class FakeSubprocess:
        PIPE = subprocess.PIPE

        @staticmethod
        def run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            return completed

    monkeypatch.setattr(worker_module, "subprocess", FakeSubprocess)


def test_signature_worker_requires_complete_response(monkeypatch: pytest.MonkeyPatch) -> None:
    qns = ["pkg.a", "pkg.b"]
    one = '{"qn": "pkg.a", "runtime_status": "ok"}\n'
    # One response then a nonzero exit: capture failure.
    _patch_worker(monkeypatch, _completed(one, returncode=1, stderr="segfault"))
    with pytest.raises(RuntimeError, match="incomplete"):
        resolve_signatures("python", qns)
    # Fewer responses but exit 0 and no partial marker: still a failure.
    _patch_worker(monkeypatch, _completed(one, returncode=0))
    with pytest.raises(RuntimeError, match="incomplete"):
        resolve_signatures("python", qns)
    # Explicit partial marker legitimizes the short response.
    _patch_worker(
        monkeypatch, _completed(one + '{"partial": true}\n', returncode=1, stderr="boom")
    )
    assert resolve_signatures("python", qns) == {
        "pkg.a": {"runtime_status": "ok"}
    }
    # A complete response passes through untouched.
    both = one + '{"qn": "pkg.b", "runtime_status": "unresolved"}\n'
    _patch_worker(monkeypatch, _completed(both))
    assert resolve_signatures("python", qns) == {
        "pkg.a": {"runtime_status": "ok"},
        "pkg.b": {"runtime_status": "unresolved"},
    }


def test_signature_worker_rejects_protocol_violations(monkeypatch: pytest.MonkeyPatch) -> None:
    qns = ["pkg.a"]
    for stdout in (
        "not json\n",
        '["pkg.a"]\n',
        '{"status": "ok"}\n',
        '{"qn": "pkg.a"}\n{"qn": "pkg.a"}\n',
        '{"qn": "pkg.other"}\n',
        '{"qn": "pkg.a"}\n{"qn": 3}\n',
    ):
        _patch_worker(monkeypatch, _completed(stdout))
        with pytest.raises(RuntimeError, match="worker"):
            resolve_signatures("python", qns)


def test_runtime_sig_worker_resolve_delegates_to_shared_implementation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert runtime_sig._worker_resolve is resolve_signatures
    qns = ["pkg.a", "pkg.b"]
    one = '{"qn": "pkg.a", "runtime_status": "ok"}\n'
    _patch_worker(monkeypatch, _completed(one, returncode=0))
    with pytest.raises(RuntimeError, match="incomplete"):
        runtime_sig.worker_resolve("python", qns)


def test_capture_fails_when_signature_worker_response_is_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _root = _snapshot_view(tmp_path, with_external=True)
    store, base, _ref = _publish(tmp_path, view)
    out = tmp_path / "capture.json"
    out.write_text("previous", encoding="utf-8")
    one = '{"qn": "pkg.callable", "runtime_status": "ok"}\n'
    _patch_worker(monkeypatch, _completed(one, returncode=1, stderr="boom"))
    with pytest.raises(RuntimeError, match="incomplete"):
        capture_artifact(
            store.open(store.reference_for_path(base)),
            signatures=True,
            python="python",
            runtime_probe=RuntimeProbeAdapter(),
        )
    # The CLI path surfaces the same failure without writing the artifact.
    with pytest.raises(RuntimeError, match="incomplete"):
        capture_cli.main(
            [
                "capture",
                "--base",
                str(base),
                "--out",
                str(out),
                "--signatures",
            ],
            graph_store=store,
            runtime_probe=RuntimeProbeAdapter(),
        )
    assert out.read_text(encoding="utf-8") == "previous"


# -- per-run evidence and the revision-level runtime_status rule -------------


def test_per_run_evidence_coexists_and_revision_status_is_last_write(
    tmp_path: Path,
) -> None:
    view, root = _snapshot_view(tmp_path)
    first = _good_row(root)
    second = _good_row(root, call_col=12, hits=1)
    enriched = apply_trace(view, _trace( [first]))
    again = apply_trace(enriched, _trace( [second]))
    evidence = [
        node for node in again.nodes().values() if "ReflexEvidence" in node.labels
    ]
    assert len(evidence) == 2
    statuses = {node.props["id"]: node.props["runtime_status"] for node in evidence}
    assert set(statuses.values()) == {"observed"}
    runtime_edges = [
        edge for edge in again.edges().values() if edge.type == "CALLS_RUNTIME"
    ]
    assert len(runtime_edges) == 2
    assert {edge.props["evidence_id"] for edge in runtime_edges} == set(statuses)
    # A later unresolved run degrades only the revision-level status; the
    # earlier run's evidence node keeps its own observed status.
    unresolved = apply_trace(
        again, _trace( [_good_row(root, callee_name="missing", call_line=9)])
    )
    _, revision = revision_of(unresolved)
    assert revision.props["runtime_status"] == "unresolved"
    evidence = [
        node for node in unresolved.nodes().values() if "ReflexEvidence" in node.labels
    ]
    assert len(evidence) == 3
    assert sorted(str(node.props["runtime_status"]) for node in evidence) == [
        "observed",
        "observed",
        "unresolved",
    ]


# -- bound analyzer result revalidation --------------------------------------


def _bound_batch(source: Any) -> EvidenceBatch:
    span = SourceSpan(
        path="flow.py",
        start_byte=None,
        end_byte=None,
        start_line=1,
        start_column=None,
        end_line=None,
        end_column=None,
    )
    endpoint = EndpointRef(
        id="fn:helper",
        kind="function",
        name="helper",
        qualified_path=None,
        span=span,
        owner=None,
    )
    claim = EvidenceClaim(
        id="claim:1",
        producer="test",
        producer_version="1",
        relation="CALL_CANDIDATE",
        endpoints=("fn:helper", "fn:helper"),
        granularity="function",
        raw_ref="raw:1",
        detail=None,
        call_site_span=None,
        attributes={},
    )
    return EvidenceBatch(
        artifact_identity="artifact:1",
        source_fingerprint=source.source_fingerprint,
        endpoints=(endpoint,),
        claims=(claim,),
        coverage={},
        diagnostics={},
        base_revision=None,
    )


def test_apply_evidence_revalidates_bound_analyzer_result() -> None:
    view, revision = base_view()
    source = snapshot()
    bound = bind_analyzer_evidence(view, revision, source, _bound_batch(source))
    binding = bound.bindings["fn:helper"]
    assert binding.status == "matched" and binding.node_key is not None

    enriched = apply_analyzer_evidence(view, revision, bound)
    assert any("ReflexEvidence" in n.labels for n in enriched.nodes().values())

    # Stale binding: the matched node is gone from the target view.
    stale = view.apply(DeleteNode(binding.node_key))
    with pytest.raises(ValueError, match="no longer resolves"):
        apply_analyzer_evidence(stale, revision, bound)

    # Source fingerprint drift between batch and revision node.
    drifted = replace(
        bound, batch=replace(bound.batch, source_fingerprint="other-fingerprint")
    )
    with pytest.raises(ValueError, match="source fingerprint"):
        apply_analyzer_evidence(view, revision, drifted)

    # Wrong revision argument.
    with pytest.raises(ValueError, match="revision"):
        apply_analyzer_evidence(view, cast(Any, "other-revision"), bound)

    # Unstamped reader.
    class _Unstamped(GraphView):
        @override
        def base_revision(self) -> GraphRevision | None:
            return None

    unstamped = _Unstamped.from_records(view.nodes(), view.edges())
    with pytest.raises(UnstampedSnapshotError):
        apply_analyzer_evidence(unstamped, revision, bound)

    # Both unresolved and ambiguous bindings impose no endpoint constraint or edge.
    statuses: tuple[EndpointBindingStatus, ...] = ("unresolved", "ambiguous")
    for status in statuses:
        loose = replace(
            bound,
            bindings={
                "fn:helper": EndpointBinding(status, reason="non-unique")
            },
        )
        assert apply_analyzer_evidence(view, revision, loose) is not None
    with pytest.raises(ValueError, match="invalid endpoint binding status"):
        EndpointBinding(cast(EndpointBindingStatus, "invalid"))


# -- annotation caller mapping ---------------------------


def test_annotate_edges_reports_caller_names_not_callee_names() -> None:
    class _Session:
        def run(self, query: str, prefix: str | None = None, **params: object) -> list[dict[str, object]]:
            if "CALLS_EXTERNAL" in query:
                return []
            return [
                {
                    "ap": "/r/alpha.py",
                    "al": 1,
                    "an": "caller_one",
                    "bn": "helper",
                    "bp": "/r/beta.py",
                    "bl": 4,
                }
            ]

    calls, callers, _external = annotate.edges(_Session(), "/r/")
    assert calls == {("/r/alpha.py", 1): ["helper"]}
    assert callers == {("/r/beta.py", 4): ["caller_one"]}


# -- review regressions -----------------------------------------------------


def test_trace_rejects_out_of_range_call_coordinates(tmp_path: Path) -> None:
    view, root = _snapshot_view(tmp_path)
    bad_coords: tuple[dict[str, object], ...] = (
        {"call_line": -1},
        {"call_line": 0},
        {"call_col": -1},
        {"call_col": -2},
    )
    for overrides in bad_coords:
        with pytest.raises(ValueError, match="invalid evidence artifact"):
            apply_trace(view, _trace([_good_row(root, **overrides)]))
    # Boundary coordinates a real tracer can emit still apply.
    applied = apply_trace(
        view, _trace([_good_row(root, call_line=1, call_col=0)])
    )
    edge = next(e for e in applied.edges().values() if e.type == "CALLS_RUNTIME")
    assert edge.props["line_number"] == 1
    assert edge.props["call_col"] == 0


def _varkw_posonly_artifact(varkw: bool = True) -> dict[str, Any]:
    # ``f(a, b, /, **kwargs)`` — both positional params are positional-only.
    return _signature_artifact(
        {
            "runtime_params": ["a", "b"],
            "runtime_arity": 2,
            "runtime_n_defaults": 0,
            "runtime_kwonly": [],
            "runtime_kwonly_required": [],
            "runtime_vararg": False,
            "runtime_varkw": varkw,
            "runtime_posonly": 2,
            "runtime_status": "ok",
        }
    )


def test_posonly_keyword_absorbed_by_varkw_classifies_ok(tmp_path: Path) -> None:
    view, _root = _snapshot_view(tmp_path, with_external=True)
    callee = ("ExternalFunction", "pkg.callable")
    # ``f(1, 2, a=3)`` binds: ``a`` is positional-only, so the keyword lands
    # in ``**kwargs`` — the flat fallback must not report KEYWORD.
    edge_view = view.apply(
        _call_edge(view, callee, arg_count=2, kw_names=["a"])
    )
    enriched = apply_signatures(edge_view, _varkw_posonly_artifact())
    edge = next(e for e in enriched.edges().values() if e.type == "CALLS_EXTERNAL")
    assert edge.props["arity_check"] == "OK"

    # Without ``**kwargs`` the same call is a genuine KEYWORD violation.
    plain = apply_signatures(edge_view, _varkw_posonly_artifact(varkw=False))
    edge = next(e for e in plain.edges().values() if e.type == "CALLS_EXTERNAL")
    assert edge.props["arity_check"] == "KEYWORD"


def test_legacy_arity_fallback_posonly_keyword_absorbed_by_varkw() -> None:
    from cerberus_bench.reflex import arityaudit

    row: dict[str, object] = {
        "star_args": False,
        "arg_count": 2,
        "kw_names": ["a"],
        "r_arity": 2,
        "r_sig_spec": None,
        "sig_spec": None,
        "r_posonly": 2,
        "posonly": 0,
        "r_n_defaults": 0,
        "n_defaults": 0,
        "r_vararg": False,
        "vararg": False,
        "r_varkw": True,
        "varkw": False,
        "r_params": ["a", "b"],
        "params": [],
        "r_kwonly": [],
        "kwonly": [],
        "r_kwonly_required": [],
        "kwonly_required": [],
    }
    assert arityaudit.classify(row) == "OK"
    row["r_varkw"] = False
    assert arityaudit.classify(row) == "KEYWORD"


def test_signature_worker_partial_still_rejects_unrequested_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    qns = ["pkg.a", "pkg.b"]
    stdout = (
        '{"qn": "pkg.a", "runtime_status": "ok"}\n'
        '{"partial": true}\n'
        '{"qn": "pkg.other", "runtime_status": "ok"}\n'
    )
    _patch_worker(monkeypatch, _completed(stdout, returncode=1, stderr="boom"))
    with pytest.raises(RuntimeError, match="unrequested"):
        resolve_signatures("python", qns)


def test_partial_signature_clears_stale_props_and_leaves_call_unverifiable(
    tmp_path: Path,
) -> None:
    view, _root = _snapshot_view(tmp_path, with_external=True)
    callee = ("ExternalFunction", "pkg.callable")
    edge_view = view.apply(_call_edge(view, callee, arg_count=2, kw_names=[]))
    full: dict[str, object] = {
        "runtime_params": ["x"],
        "runtime_arity": 1,
        "runtime_n_defaults": 0,
        "runtime_kwonly": [],
        "runtime_kwonly_required": [],
        "runtime_vararg": False,
        "runtime_varkw": False,
        "runtime_posonly": 0,
        "runtime_sig_spec": json.dumps(
            [{"name": "x", "kind": "pos_or_kw", "default": False}]
        ),
        "runtime_sig": "(x)",
        "runtime_return_type": "int",
        "runtime_param_types": json.dumps({"x": "int"}),
        "runtime_status": "ok",
    }
    stamped = apply_signatures(edge_view, _signature_artifact(full))
    edge = next(e for e in stamped.edges().values() if e.type == "CALLS_EXTERNAL")
    assert edge.props["arity_check"] == "POSITIONAL"

    # A partial signature with runtime_arity: 0 and no runtime_params must not
    # raise TypeError, must clear stale runtime_* props, and must leave the
    # call UNVERIFIABLE rather than treating missing params as [].
    partial_zero = apply_signatures(stamped, _signature_artifact({"runtime_arity": 0}))
    node = partial_zero.node(callee)
    assert node is not None
    assert node.props["runtime_arity"] == 0
    for stale_prop in (
        "runtime_params",
        "runtime_n_defaults",
        "runtime_kwonly",
        "runtime_kwonly_required",
        "runtime_sig_spec",
        "runtime_vararg",
        "runtime_varkw",
        "runtime_posonly",
        "runtime_sig",
        "runtime_return_type",
        "runtime_param_types",
        "runtime_status",
    ):
        assert stale_prop not in node.props
    edge = next(
        e for e in partial_zero.edges().values() if e.type == "CALLS_EXTERNAL"
    )
    assert edge.props["arity_check"] == "UNVERIFIABLE"

    # Other partial runtime payloads (missing flat fields or length mismatch)
    # also degrade safely to UNVERIFIABLE.
    partial_payloads: tuple[dict[str, object], ...] = (
        {"runtime_arity": 1, "runtime_params": ["x"]},
        {"runtime_arity": 2, "runtime_params": ["x"]},
    )
    for partial in partial_payloads:
        resigned = apply_signatures(stamped, _signature_artifact(partial))
        edge = next(
            e for e in resigned.edges().values() if e.type == "CALLS_EXTERNAL"
        )
        assert edge.props["arity_check"] == "UNVERIFIABLE"


def test_trace_rejects_out_of_range_definition_lines_and_hit_counts(tmp_path: Path) -> None:
    view, root = _snapshot_view(tmp_path)
    store, base, _ref = _publish(tmp_path, view)
    target = tmp_path / "existing.rl"
    store.publish(GraphSnapshot.from_graph(view), SnapshotTarget(target))
    before = target.read_bytes()

    bad_ranges: tuple[dict[str, object], ...] = (
        {"caller_line": 0},
        {"caller_line": -1},
        {"callee_line": 0},
        {"callee_line": -1},
        {"hits": -1},
        {"hits": -5},
    )
    for overrides in bad_ranges:
        bad_artifact = _trace([_good_row(root, **overrides)])
        with pytest.raises(ValueError, match="invalid evidence artifact"):
            apply_trace(view, bad_artifact)
        bad_file = tmp_path / "bad-range-trace.json"
        bad_file.write_text(json.dumps(bad_artifact), encoding="utf-8")
        with pytest.raises(ValueError, match="invalid evidence artifact"):
            capture_cli.main(
                [
                    "apply",
                    "--base",
                    str(base),
                    "--target",
                    str(target),
                    "--trace",
                    str(bad_file),
                ],
                graph_store=store,
            )
        assert target.read_bytes() == before

    # Valid boundary values: caller_line/callee_line == 1 and hits == 0.
    zero_hits = apply_trace(
        view,
        _trace([_good_row(root, caller_line=1, callee_line=1, hits=0)]),
    )
    _, revision = revision_of(zero_hits)
    assert revision.props["runtime_status"] == "unresolved"
    assert not any(
        e.type == "CALLS_RUNTIME" for e in zero_hits.edges().values()
    )


def test_runtime_subprocess_scripts_use_stdlib_only_under_isolated_interpreter() -> None:
    import ast
    import os
    import sys

    runtime_dir = Path(worker_module.__file__).resolve().parent
    for name in ("_probe_impl.py", "_worker.py", "_tracer.py"):
        tree = ast.parse((runtime_dir / name).read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module.split(".")[0]] if node.module else []
            else:
                continue
            allowed = sys.stdlib_module_names
            for mod in mods:
                assert mod in allowed, f"{name} imports non-stdlib module {mod!r}"

    # Verify _worker.py runs cleanly in isolated mode without bench on sys.path.
    proc = subprocess.run(
        [sys.executable, "-I", str(worker_module.WORKER)],
        input='{"qn": "json.dumps"}\n',
        capture_output=True,
        text=True,
        env={"SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    row = json.loads(proc.stdout.strip())
    assert row["qn"] == "json.dumps"
    assert row["runtime_status"] == "ok"


def test_capture_trace_runs_isolated_tracer_under_adapters_runtime(tmp_path: Path) -> None:
    from cerberus_bench.reflex.adapters.runtime.tracer import capture_trace

    script = tmp_path / "sample_trace.py"
    script.write_text(
        "def callee(x):\n    return x + 1\n\ndef caller():\n    return callee(2)\n\ncaller()\n",
        encoding="utf-8",
    )
    rows, status = capture_trace(tmp_path, [str(script)])
    assert status == 0
    assert any(
        r["caller_name"] == "caller" and r["callee_name"] == "callee" and r["hits"] == 1
        for r in rows
    )
