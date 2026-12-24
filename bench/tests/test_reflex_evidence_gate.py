"""Slice 4 exit-gate coverage for snapshot-backed evidence and retrieval."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import hashlib
import importlib.util
import json
import math
from pathlib import Path
from typing import Any, cast, override

import pytest

from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.app.evidence import (
    apply_proposal,
    apply_signatures,
    apply_trace,
    capture_artifact,
    manifest_fingerprint,
    revision_of,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.app.retrieval import attach_embeddings, index_metadata, search
from cerberus_bench.reflex.cli import capture as capture_cli
from cerberus_bench.reflex.cli import retrieve as retrieval_cli
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, Node, NodeKey, node_key_of
from cerberus_bench.reflex.model.graph.revision import GraphRevision
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot, SnapshotRef, SnapshotTarget
from cerberus_bench.reflex.model.retrieval.retrieval import IndexMetadata
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.graph.store import UnstampedSnapshotError

REVISION = "rev-slice4"


def _source_entries(root: Path, files: dict[str, str]) -> list[dict[str, object]]:
    root.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, object]] = []
    for name, text in sorted(files.items()):
        path = root / name
        path.write_text(text, encoding="utf-8")
        payload = path.read_bytes()
        entries.append(
            {
                "path": name,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
            }
        )
    return entries


def _snapshot_view(
    tmp_path: Path,
    *,
    chunks: Sequence[tuple[str, int, int, int, str, str | None]] = (),
    extra_functions: Sequence[tuple[str, str, int, int]] = (),
    with_external: bool = True,
    with_call_edge: bool = False,
    revision: str = REVISION,
) -> tuple[GraphView, Path]:
    root = tmp_path / "root"
    files = {
        "alpha.py": "def caller_one():\n    helper()\n",
        "beta.py": "def helper(x):\n    return x\n",
    }
    entries = _source_entries(root, files)
    nodes: dict[NodeKey, Node] = {}
    edges: dict[EdgeKey, Edge] = {}

    def add(
        labels: list[str],
        props: dict[str, Any],
        key: NodeKey | None = None,
    ) -> NodeKey:
        node_key = key if key is not None else node_key_of(labels, props)
        nodes[node_key] = Node(frozenset(labels), props)
        return node_key

    for name in files:
        add(
            ["File"],
            {"path": (root / name).as_posix(), "relative_path": name},
        )
    alpha = (root / "alpha.py").as_posix()
    beta = (root / "beta.py").as_posix()
    caller_key = add(
        ["Function"],
        {
            "name": "caller_one",
            "path": alpha,
            "line_number": 7,
            "occurrence_index": 0,
        },
    )
    add(
        ["Function"],
        {"name": "helper", "path": beta, "line_number": 4, "occurrence_index": 0},
    )
    for name, file_name, line, occurrence in extra_functions:
        add(
            ["Function"],
            {
                "name": name,
                "path": (root / file_name).as_posix(),
                "line_number": line,
                "occurrence_index": occurrence,
            },
        )
    if with_external:
        callable_key = add(
            ["ExternalFunction"],
            {"name": "callable", "qualified_name": "pkg.callable"},
        )
        add(
            ["ExternalFunction"],
            {"name": "missing", "qualified_name": "pkg.missing"},
        )
        if with_call_edge:
            edges[("CALLS_EXTERNAL", caller_key, callable_key, 0)] = Edge(
                "CALLS_EXTERNAL",
                caller_key,
                callable_key,
                {
                    "arg_count": 2,
                    "kw_names": [],
                    "star_args": False,
                    "line_number": 8,
                    "call_col": 4,
                    "source": "fixture",
                },
            )
    for chunk_path, index, start, end, text, context in chunks:
        props: dict[str, object] = {
            "path": chunk_path,
            "chunk_index": index,
            "start_line": start,
            "end_line": end,
            "text": text,
        }
        if context is not None:
            props["context"] = context
        add(["Chunk"], props)
    add(
        ["ReflexRevision"],
        {
            "revision": revision,
            "root": root.as_posix(),
            "source_fingerprint": manifest_fingerprint(entries),
            "runtime_status": "pending",
        },
    )
    return GraphView.from_records(nodes, edges), root


def _publish(
    tmp_path: Path, view: GraphView, name: str = "base.rl"
) -> tuple[RelateStore, Path, SnapshotRef]:
    store = RelateStore()
    target = tmp_path / name
    ref = store.publish(GraphSnapshot.from_graph(view), SnapshotTarget(target))
    return store, target, ref


def _row(root: Path, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "caller_path": (root / "alpha.py").as_posix(),
        "caller_name": "caller_one",
        "caller_line": 7,
        "callee_path": (root / "beta.py").as_posix(),
        "callee_name": "helper",
        "callee_line": 4,
        "call_line": 8,
        "call_col": 11,
        "hits": 2,
    }
    row.update(overrides)
    return row


class _Probe:
    def __init__(
        self,
        *,
        rows: Sequence[dict[str, Any]] | None = None,
        exit_code: int = 0,
        signatures: dict[str, dict[str, Any]] | None = None,
        on_capture: Callable[[Path, list[str]], None] | None = None,
    ) -> None:
        self.rows = list(rows or [])
        self.exit_code = exit_code
        self.signatures = dict(signatures or {})
        self.on_capture = on_capture
        self.root: Path | None = None
        self.workload: list[str] | None = None
        self.python: str | None = None
        self.names: list[str] | None = None
        self.capture_calls = 0

    def capture_trace(
        self, root: Path, workload: Sequence[str]
    ) -> tuple[list[dict[str, Any]], int]:
        self.capture_calls += 1
        self.root = root
        self.workload = list(workload)
        if self.on_capture is not None:
            self.on_capture(root, list(workload))
        return list(self.rows), self.exit_code

    def resolve_signatures(
        self, python: str, qualified_names: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        self.python = python
        self.names = list(qualified_names)
        return {
            name: self.signatures.get(name, {"runtime_status": "unresolved"})
            for name in qualified_names
        }


def _materialized(
    reader: GraphReader,
) -> tuple[
    dict[NodeKey, tuple[frozenset[str], dict[str, object]]],
    dict[EdgeKey, tuple[str, NodeKey, NodeKey, dict[str, object]]],
]:
    return (
        {key: (node.labels, dict(node.props)) for key, node in reader.nodes().items()},
        {key: (edge.type, edge.start, edge.end, dict(edge.props)) for key, edge in reader.edges().items()},
    )


def test_end_to_end_capture_apply_index_query_retains_revision(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    view, root = _snapshot_view(
        tmp_path,
        chunks=[
            ("docs/a.py", 0, 1, 2, "alpha text", "alpha context"),
            ("docs/b.py", 0, 1, 2, "beta text", None),
        ],
    )
    store, base, base_ref = _publish(tmp_path, view)
    base_bytes = base.read_bytes()
    base_reader = store.open(base_ref)
    assert base_reader.base_revision() == GraphRevision(
        REVISION,
        root.as_posix(),
        manifest_fingerprint(
            [
                {
                    "path": name,
                    "sha256": hashlib.sha256((root / name).read_bytes()).hexdigest(),
                    "bytes": len((root / name).read_bytes()),
                }
                for name in ("alpha.py", "beta.py")
            ]
        ),
        "pending",
    )

    probe = _Probe(rows=[_row(root)])
    artifact = tmp_path / "artifact.json"
    rc = capture_cli.main(
        [
            "capture",
            "--base",
            str(base),
            "--out",
            str(artifact),
            "--signatures",
            "--",
            "pytest",
            "-q",
        ],
        graph_store=store,
        runtime_probe=probe,
    )
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 0
    assert set(payload) == {"runtime_capture_seconds"}
    assert payload["runtime_capture_seconds"] >= 0
    assert probe.root == root
    assert probe.workload == ["pytest", "-q"]
    assert probe.names == ["pkg.callable", "pkg.missing"]
    saved = json.loads(artifact.read_text(encoding="utf-8"))
    assert saved == {
        "revision": REVISION,
        "rows": [_row(root)],
        "workload": ["pytest", "-q"],
        "exit_code": 0,
        "signatures": {
            "pkg.callable": {"runtime_status": "unresolved"},
            "pkg.missing": {"runtime_status": "unresolved"},
        },
    }
    assert base.read_bytes() == base_bytes

    enriched = tmp_path / "enriched.rl"
    rc = capture_cli.main(
        ["apply", "--base", str(base), "--target", str(enriched), "--trace", str(artifact)],
        graph_store=store,
    )
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 0
    assert set(payload) == {"evidence_queryable_seconds"}
    assert payload["evidence_queryable_seconds"] >= 0
    assert base.read_bytes() == base_bytes
    enriched_ref = store.reference_for_path(enriched)
    assert enriched_ref.artifact_id != base_ref.artifact_id
    enriched_reader = store.open(enriched_ref)
    assert enriched_reader.base_revision() == GraphRevision(
        REVISION,
        root.as_posix(),
        manifest_fingerprint(
            [
                {
                    "path": name,
                    "sha256": hashlib.sha256((root / name).read_bytes()).hexdigest(),
                    "bytes": len((root / name).read_bytes()),
                }
                for name in ("alpha.py", "beta.py")
            ]
        ),
        "observed",
    )
    runtime_edges = [
        edge for edge in enriched_reader.edges().values() if edge.type == "CALLS_RUNTIME"
    ]
    assert len(runtime_edges) == 1
    assert runtime_edges[0].props["hits"] == 2
    assert any(
        "ReflexEvidence" in node.labels
        and node.props.get("kind") == "runtime"
        for node in enriched_reader.nodes().values()
    )
    enriched_graph = _materialized(enriched_reader)

    # Replaying the same artifact is an idempotent graph update.
    rc = capture_cli.main(
        ["apply", "--base", str(base), "--target", str(enriched), "--trace", str(artifact)],
        graph_store=store,
    )
    capsys.readouterr()
    assert rc == 0
    assert _materialized(store.open(store.reference_for_path(enriched))) == enriched_graph
    assert base.read_bytes() == base_bytes

    class Embedder:
        provider = "fixture"
        model = "fixture-1"

        def __init__(self) -> None:
            self.query_calls = 0

        def embed_documents(self, documents: Sequence[str]) -> list[list[float]]:
            return [[1.0, float(index)] for index, _ in enumerate(documents)]

        def embed_document_groups(
            self, groups: Sequence[Sequence[str]]
        ) -> list[list[float]]:
            return self.embed_documents([text for group in groups for text in group])

        def embed_queries(self, queries: Sequence[str]) -> list[list[float]]:
            self.query_calls += len(queries)
            return [[1.0, 0.0] for _ in queries]

    class Reranker:
        def __init__(self, model: str) -> None:
            self.model = model
            self.calls: list[tuple[str, list[str], int]] = []

        def rank(
            self, query: str, candidates: Sequence[str], *, top_k: int
        ) -> list[int]:
            self.calls.append((query, list(candidates), top_k))
            return list(reversed(range(top_k)))

    embedder = Embedder()

    def _embedder_factory(*_args: object, **_kwargs: object) -> Embedder:
        return embedder

    indexed = tmp_path / "indexed.rl"
    rc = retrieval_cli.main(
        [
            "index",
            "--base",
            str(enriched),
            "--target",
            str(indexed),
            "--provider",
            "fixture",
            "--model",
            "fixture-1",
            "--dimensions",
            "2",
        ],
        graph_store=store,
        embedder_factory=_embedder_factory,
    )
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 0
    assert set(payload) == {"semantic_queryable_seconds"}
    indexed_ref = store.reference_for_path(indexed)
    assert len({base_ref.artifact_id, enriched_ref.artifact_id, indexed_ref.artifact_id}) == 3
    indexed_reader = store.open(indexed_ref)
    assert indexed_reader.base_revision() == GraphRevision(
        REVISION,
        root.as_posix(),
        manifest_fingerprint(
            [
                {
                    "path": name,
                    "sha256": hashlib.sha256((root / name).read_bytes()).hexdigest(),
                    "bytes": len((root / name).read_bytes()),
                }
                for name in ("alpha.py", "beta.py")
            ]
        ),
        "observed",
    )
    assert index_metadata(indexed_reader) == IndexMetadata("fixture", "fixture-1", 2)
    revision_props = next(
        node.props
        for node in indexed_reader.nodes().values()
        if "ReflexRevision" in node.labels
    )
    assert revision_props["embedding_provider"] == "fixture"
    assert revision_props["embedding_model"] == "fixture-1"
    assert revision_props["embedding_dimensions"] == 2
    chunks = [
        node.props
        for node in indexed_reader.nodes().values()
        if "Chunk" in node.labels
    ]
    assert len(chunks) == 2
    assert all(
        isinstance(vector := props["semantic_vector"], (list, tuple))
        and len(vector) == 2
        for props in chunks
    )
    assert any(edge.type == "CALLS_RUNTIME" for edge in indexed_reader.edges().values())

    # Querying uses the recorded metadata, reranks the bounded set, and does
    # not rewrite the artifact.
    factory_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def embedder_factory(*args: object, **kwargs: object) -> Embedder:
        factory_calls.append((args, kwargs))
        return embedder

    rerankers: list[Reranker] = []

    def reranker_factory(model: str) -> Reranker:
        reranker = Reranker(model)
        rerankers.append(reranker)
        return reranker

    indexed_bytes = indexed.read_bytes()
    rc = retrieval_cli.main(
        [
            "query",
            "--base",
            str(indexed),
            "--top-k",
            "1",
            "--rerank",
            "fixture-rerank",
            "alpha",
        ],
        graph_store=store,
        embedder_factory=embedder_factory,
        reranker_factory=reranker_factory,
    )
    query_payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 0
    assert set(query_payload) == {"semantic_query_seconds", "hits"}
    assert query_payload["semantic_query_seconds"] >= 0
    assert len(query_payload["hits"]) == 1
    assert factory_calls == [(("fixture", "fixture-1"), {"dimensions": 2})]
    assert rerankers[0].model == "fixture-rerank"
    assert len(rerankers[0].calls) == 1
    assert rerankers[0].calls[0][2] == 1
    assert indexed.read_bytes() == indexed_bytes


def test_unstamped_and_mismatched_evidence_is_rejected_before_binding(
    tmp_path: Path,
) -> None:
    view, root = _snapshot_view(tmp_path)

    class Unstamped(GraphView):
        @override
        def base_revision(self) -> GraphRevision | None:
            return None

    unstamped = Unstamped.from_records(view.nodes(), view.edges())
    assert revision_of(unstamped)[1].props["revision"] == REVISION
    artifacts: list[tuple[Callable[[GraphReader, dict[str, Any]], object], dict[str, Any]]] = [
        (apply_trace, {"revision": REVISION, "rows": []}),
        (apply_signatures, {"revision": REVISION, "signatures": {}}),
        (apply_proposal, {"revision": REVISION, "proposal": None}),
    ]
    for apply_fn, artifact in artifacts:
        with pytest.raises(UnstampedSnapshotError):
            apply_fn(unstamped, artifact)
    with pytest.raises(UnstampedSnapshotError):
        capture_artifact(unstamped, signatures=True)
    assert set(unstamped.nodes()) == set(view.nodes())

    mismatched: dict[str, Any] = {"revision": "other"}
    before = _materialized(view)
    for apply_fn, artifact in [
        (apply_trace, mismatched | {"rows": []}),
        (apply_signatures, mismatched | {"signatures": {}}),
        (apply_proposal, mismatched | {"proposal": None}),
    ]:
        with pytest.raises(ValueError, match="revision"):
            apply_fn(view, artifact)
    assert _materialized(view) == before

    store, base, base_ref = _publish(tmp_path, view)
    existing = tmp_path / "existing.rl"
    store.publish(GraphSnapshot.from_graph(view), SnapshotTarget(existing))
    existing_bytes = existing.read_bytes()
    bad_trace = tmp_path / "bad-trace.json"
    bad_trace.write_text(
        json.dumps({"revision": "other", "rows": [_row(root)]}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="revision"):
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(existing),
                "--trace",
                str(bad_trace),
            ],
            graph_store=store,
        )
    assert existing.read_bytes() == existing_bytes


def test_capture_rejects_source_changes_during_and_before_capture(
    tmp_path: Path,
) -> None:
    view, root = _snapshot_view(tmp_path)
    store, base, _ref = _publish(tmp_path, view)
    base_bytes = base.read_bytes()
    out = tmp_path / "capture.json"
    out.write_text("previous", encoding="utf-8")

    def mutate_during(_root: Path, _workload: list[str]) -> None:
        (root / "alpha.py").write_text("changed during capture\n", encoding="utf-8")

    probe = _Probe(rows=[_row(root)], on_capture=mutate_during)
    with pytest.raises(ValueError, match="source changed during runtime capture"):
        capture_cli.main(
            ["capture", "--base", str(base), "--out", str(out), "--", "pytest"],
            graph_store=store,
            runtime_probe=probe,
        )
    assert out.read_text(encoding="utf-8") == "previous"
    assert base.read_bytes() == base_bytes

    (root / "alpha.py").write_text("changed before capture\n", encoding="utf-8")
    untouched = _Probe(rows=[_row(root)])
    with pytest.raises(ValueError, match="source files differ"):
        capture_cli.main(
            ["capture", "--base", str(base), "--out", str(out), "--", "pytest"],
            graph_store=store,
            runtime_probe=untouched,
        )
    assert untouched.capture_calls == 0
    assert out.read_text(encoding="utf-8") == "previous"
    assert base.read_bytes() == base_bytes


def test_capture_envelope_exit_status_and_signature_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    view, root = _snapshot_view(tmp_path, with_external=True)
    store, base, _ref = _publish(tmp_path, view)
    artifact = tmp_path / "artifact.json"
    signature_props: dict[str, Any] = {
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
        "runtime_status": "ok",
    }
    probe = _Probe(
        rows=[_row(root)],
        exit_code=7,
        signatures={"pkg.callable": signature_props},
    )
    rc = capture_cli.main(
        [
            "capture",
            "--base",
            str(base),
            "--out",
            str(artifact),
            "--python",
            "custom-python",
            "--signatures",
            "--",
            "pytest",
            "tests",
        ],
        graph_store=store,
        runtime_probe=probe,
    )
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 0
    assert set(payload) == {"runtime_capture_seconds"}
    assert probe.python == "custom-python"
    assert probe.names == ["pkg.callable", "pkg.missing"]
    saved = json.loads(artifact.read_text(encoding="utf-8"))
    assert saved == {
        "revision": REVISION,
        "rows": [_row(root)],
        "workload": ["pytest", "tests"],
        "exit_code": 7,
        "signatures": {
            "pkg.callable": signature_props,
            "pkg.missing": {"runtime_status": "unresolved"},
        },
    }

    enriched = tmp_path / "enriched.rl"
    assert (
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(enriched),
                "--trace",
                str(artifact),
            ],
            graph_store=store,
        )
        == 0
    )
    capsys.readouterr()
    opened = store.open(store.reference_for_path(enriched))
    opened_rev = opened.base_revision()
    assert opened_rev is not None
    assert opened_rev.runtime_status == "unresolved"
    runtime = next(
        edge for edge in opened.edges().values() if edge.type == "CALLS_RUNTIME"
    )
    assert runtime.props["hits"] == 2
    evidence_node = next(
        node
        for node in opened.nodes().values()
        if "ReflexEvidence" in node.labels and node.props["kind"] == "runtime"
    )
    assert evidence_node.props["unresolved_count"] == 0
    assert evidence_node.props["runtime_status"] == "unresolved"
    payload = evidence_node.props["payload"]
    assert isinstance(payload, str)
    assert json.loads(payload) == saved
    signed = next(
        node
        for node in opened.nodes().values()
        if node.props.get("qualified_name") == "pkg.callable"
    )
    assert signed.props["runtime_source"] == "inspect"
    assert signed.props["runtime_arity"] == 1
    missing = next(
        node
        for node in opened.nodes().values()
        if node.props.get("qualified_name") == "pkg.missing"
    )
    assert missing.props["runtime_status"] == "unresolved"
    assert "runtime_arity" not in missing.props


def test_trace_keeps_partial_matches_and_reports_unresolved_and_ambiguous(
    tmp_path: Path,
) -> None:
    view, root = _snapshot_view(
        tmp_path,
        extra_functions=[("twinned", "beta.py", 6, 0), ("twinned", "beta.py", 8, 0)],
    )
    good = _row(root)
    repeated = _row(root, hits=1)
    missing = _row(root, callee_name="missing", call_line=9, call_col=3)
    ambiguous = _row(
        root,
        callee_path=(root / "beta.py").as_posix(),
        callee_name="twinned",
        callee_line=7,
        call_line=10,
        call_col=5,
    )
    zero_hits = _row(root, callee_name="helper", call_line=11, hits=0)
    artifact = {
        "revision": REVISION,
        "rows": [good, repeated, missing, ambiguous, zero_hits],
        "exit_code": 0,
    }
    enriched = apply_trace(view, artifact)
    runtime_edges = [
        edge for edge in enriched.edges().values() if edge.type == "CALLS_RUNTIME"
    ]
    assert len(runtime_edges) == 1
    assert runtime_edges[0].props["hits"] == 3
    assert runtime_edges[0].props["observations"] == 1
    _, revision = revision_of(enriched)
    assert revision.props["runtime_status"] == "unresolved"
    evidence = [
        node
        for node in enriched.nodes().values()
        if "ReflexEvidence" in node.labels
    ]
    assert len(evidence) == 1
    assert evidence[0].props["unresolved_count"] == 3
    assert evidence[0].props["runtime_status"] == "unresolved"

    nonzero_exit = apply_trace(
        view,
        {"revision": REVISION, "rows": [good], "exit_code": 2},
    )
    assert revision_of(nonzero_exit)[1].props["runtime_status"] == "unresolved"
    nonzero_evidence = next(
        node
        for node in nonzero_exit.nodes().values()
        if "ReflexEvidence" in node.labels
    )
    assert nonzero_evidence.props["unresolved_count"] == 0
    assert any(
        edge.type == "CALLS_RUNTIME" for edge in nonzero_exit.edges().values()
    )


def test_proposal_abstention_replay_and_failures_leave_targets_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    view, root = _snapshot_view(tmp_path)
    store, base, _ref = _publish(tmp_path, view)
    abstain: dict[str, Any] = {"revision": REVISION, "proposal": {"verdict": "ABSTAIN"}}
    assert apply_proposal(view, abstain) is view
    assert apply_proposal(view, {"revision": REVISION, "proposal": None}) is view
    recommendation: dict[str, Any] = {
        "revision": REVISION,
        "evidence": {"ev:1": {"path": (root / "alpha.py").as_posix(), "line": 8}},
        "proposal": {
            "verdict": "RECOMMEND",
            "subject": "caller_one",
            "object": "helper",
            "predicate": "MAY_CALL",
            "evidence": ["ev:1"],
            "counterevidence": [],
            "context": [],
        },
    }
    applied = apply_proposal(view, recommendation)
    inferred = [
        edge for edge in applied.edges().values() if edge.type == "INFERRED_RELATIONSHIP"
    ]
    assert len(inferred) == 1
    assert inferred[0].props["predicate"] == "MAY_CALL"
    assert inferred[0].props["status"] == "inferred"
    evidence_node = next(
        node
        for node in applied.nodes().values()
        if "ReflexEvidence" in node.labels
    )
    assert json.loads(str(evidence_node.props["payload"])) == recommendation
    assert inferred[0].props["evidence_id"] == evidence_node.props["id"]

    proposal_path = tmp_path / "proposal.json"
    proposal_path.write_text(json.dumps(recommendation), encoding="utf-8")
    target = tmp_path / "proposed.rl"
    for _ in range(2):
        assert (
            capture_cli.main(
                [
                    "apply",
                    "--base",
                    str(base),
                    "--target",
                    str(target),
                    "--proposal",
                    str(proposal_path),
                ],
                graph_store=store,
            )
            == 0
        )
        capsys.readouterr()
    proposed_reader = store.open(store.reference_for_path(target))
    assert len(
        [
            edge
            for edge in proposed_reader.edges().values()
            if edge.type == "INFERRED_RELATIONSHIP"
        ]
    ) == 1
    target_bytes = target.read_bytes()

    invalid = recommendation | {
        "proposal": recommendation["proposal"] | {"evidence": ["missing:1"]}
    }
    invalid_path = tmp_path / "invalid-proposal.json"
    invalid_path.write_text(json.dumps(invalid), encoding="utf-8")
    with pytest.raises(ValueError, match="evidence IDs"):
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(target),
                "--proposal",
                str(invalid_path),
            ],
            graph_store=store,
        )
    assert target.read_bytes() == target_bytes


def test_signature_apply_stamps_evidence_and_runs_arity_audit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    view, root = _snapshot_view(tmp_path, with_call_edge=True)
    store, base, _ref = _publish(tmp_path, view)
    signature_props: dict[str, Any] = {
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
        "runtime_status": "ok",
    }
    artifact = {
        "revision": REVISION,
        "signatures": {
            "pkg.callable": signature_props,
            "pkg.missing": {"runtime_status": "unresolved"},
        },
    }
    artifact_path = tmp_path / "signatures.json"
    artifact_path.write_text(json.dumps(artifact), encoding="utf-8")
    signed = tmp_path / "signed.rl"
    assert (
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(signed),
                "--trace",
                str(artifact_path),
            ],
            graph_store=store,
        )
        == 0
    )
    capsys.readouterr()
    opened = store.open(store.reference_for_path(signed))
    call_edge = next(
        edge for edge in opened.edges().values() if edge.type == "CALLS_EXTERNAL"
    )
    assert call_edge.props["arity_check"] == "POSITIONAL"
    assert call_edge.props["arg_count"] == 2
    evidence = next(
        node
        for node in opened.nodes().values()
        if "ReflexEvidence" in node.labels
    )
    assert evidence.props["kind"] == "signatures"
    payload = evidence.props["payload"]
    assert isinstance(payload, str)
    assert json.loads(payload) == artifact
    callable_node = next(
        node
        for node in opened.nodes().values()
        if node.props.get("qualified_name") == "pkg.callable"
    )
    assert callable_node.props["runtime_params"] == ["x"]
    assert callable_node.props["runtime_arity"] == 1
    assert callable_node.props["runtime_status"] == "ok"
    assert callable_node.props["runtime_source"] == "inspect"
    assert callable_node.props["runtime_evidence_id"] == evidence.props["id"]
    missing_node = next(
        node
        for node in opened.nodes().values()
        if node.props.get("qualified_name") == "pkg.missing"
    )
    assert missing_node.props["runtime_status"] == "unresolved"
    assert "runtime_arity" not in missing_node.props

    signed_graph = _materialized(opened)
    assert (
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(signed),
                "--trace",
                str(artifact_path),
            ],
            graph_store=store,
        )
        == 0
    )
    capsys.readouterr()
    assert _materialized(store.open(store.reference_for_path(signed))) == signed_graph

    with pytest.raises(ValueError, match="runtime arity audit failed"):
        apply_signatures(view, artifact, arity_audit=lambda _stamped: 1)


def test_evidence_cli_argument_errors_and_separate_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    view, root = _snapshot_view(tmp_path)
    store, base, _ref = _publish(tmp_path, view)
    base_bytes = base.read_bytes()
    with pytest.raises(SystemExit) as exc:
        capture_cli.main(
            [
                "capture",
                "--base",
                str(base),
                "--out",
                str(tmp_path / "out.json"),
            ],
            graph_store=store,
            runtime_probe=_Probe(),
        )
    assert exc.value.code == 2
    assert "capture requires a workload" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        capture_cli.main(
            [
                "capture",
                "--base",
                str(tmp_path / "missing.rl"),
                "--out",
                str(tmp_path / "out.json"),
                "--signatures",
            ],
            graph_store=store,
            runtime_probe=_Probe(),
        )
    assert exc.value.code == 2
    assert "--base must name a published .rl file" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(base),
                "--trace",
                str(tmp_path / "trace.json"),
            ],
            graph_store=store,
        )
    assert exc.value.code == 2
    assert "separate .rl snapshot" in capsys.readouterr().err
    assert base.read_bytes() == base_bytes
    with pytest.raises(SystemExit) as exc:
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(tmp_path / "target.rl"),
            ],
            graph_store=store,
        )
    assert exc.value.code == 2
    assert "requires --trace or --proposal" in capsys.readouterr().err
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"revision": REVISION}), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        capture_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(tmp_path / "target.rl"),
                "--trace",
                str(empty),
            ],
            graph_store=store,
        )
    assert exc.value.code == 2
    assert "neither rows nor signatures" in capsys.readouterr().err
    def _unused_embedder(*_args: object, **_kwargs: object) -> None:
        return None

    with pytest.raises(SystemExit) as exc:
        retrieval_cli.main(
            [
                "index",
                "--base",
                str(base),
                "--target",
                str(base),
                "--provider",
                "fixture",
                "--model",
                "fixture-1",
            ],
            graph_store=store,
            embedder_factory=_unused_embedder,
        )
    assert exc.value.code == 2
    assert "separate .rl snapshot" in capsys.readouterr().err
    assert base.read_bytes() == base_bytes


def test_retrieval_contextual_grouping_and_chunk_alignment(tmp_path: Path) -> None:
    chunks = [
        ("docs/a.py", 0, 1, 3, "alpha zero", "context zero"),
        ("docs/a.py", 1, 4, 6, "alpha one", None),
        ("docs/b.py", 0, 1, 3, "beta zero", "context beta"),
    ]

    def vector_for(text: str) -> list[float]:
        return [float(len(text)), float(text.count(" ") + 1)]

    class GroupedProvider:
        provider = "pplx"
        model = "pplx-1"

        def __init__(self) -> None:
            self.groups: list[list[str]] | None = None
            self.documents: list[str] | None = None
            self.queries: list[str] = []

        def embed_document_groups(
            self, groups: Sequence[Sequence[str]]
        ) -> list[list[float]]:
            self.groups = [list(group) for group in groups]
            return [vector_for(text) for group in groups for text in group]

        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            self.documents = list(texts)
            raise AssertionError("grouped provider must use document groups")

        def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
            self.queries.extend(texts)
            return [[1.0, 0.0] for _ in texts]

    view, _root = _snapshot_view(tmp_path, chunks=chunks)
    grouped = GroupedProvider()
    indexed = attach_embeddings(view, grouped)
    assert grouped.groups == [["alpha zero", "alpha one"], ["beta zero"]]
    assert grouped.documents is None
    assert not any("semantic_vector" in node.props for node in view.nodes().values())
    for node in indexed.nodes().values():
        if "Chunk" not in node.labels:
            continue
        expected = vector_for(str(node.props["text"]))
        magnitude = math.hypot(*expected)
        expected_unit = [value / magnitude for value in expected]
        actual = cast(list[float], node.props["semantic_vector"])
        assert all(math.isclose(a, b, rel_tol=1e-12) for a, b in zip(actual, expected_unit))
    revision_props = indexed.base_revision()
    assert revision_props is not None
    _, indexed_revision = revision_of(indexed)
    assert indexed_revision.props["embedding_dimensions"] == 2

    class DocumentProvider:
        provider = "openai"
        model = "text-embedding"

        def __init__(self) -> None:
            self.texts: list[str] | None = None

        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            self.texts = list(texts)
            return [vector_for(text) for text in texts]

        def embed_document_groups(
            self, groups: Sequence[Sequence[str]]
        ) -> list[list[float]]:
            return self.embed_documents([text for group in groups for text in group])

        def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

    documents = DocumentProvider()
    indexed_flat = attach_embeddings(view, documents)
    assert documents.texts == [
        "context zero\n\nalpha zero",
        "alpha one",
        "context beta\n\nbeta zero",
    ]
    for node in indexed_flat.nodes().values():
        if "Chunk" not in node.labels:
            continue
        contextual = "\n\n".join(
            str(part)
            for part in (node.props.get("context"), node.props["text"])
            if part
        )
        expected = vector_for(contextual)
        magnitude = math.hypot(*expected)
        actual = cast(list[float], node.props["semantic_vector"])
        assert all(
            math.isclose(a, b / magnitude, rel_tol=1e-12)
            for a, b in zip(actual, expected)
        )


def test_retrieval_rejects_invalid_batches_and_mismatches(tmp_path: Path) -> None:
    view, root = _snapshot_view(
        tmp_path,
        chunks=[
            ("docs/a.py", 0, 1, 2, "a", None),
            ("docs/a.py", 1, 3, 4, "b", None),
            ("docs/b.py", 0, 1, 2, "c", None),
        ],
    )

    class Good:
        provider = "fixture"
        model = "fixture-1"

        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

        def embed_document_groups(
            self, groups: Sequence[Sequence[str]]
        ) -> list[list[float]]:
            return self.embed_documents([text for group in groups for text in group])

        def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

    class Short(Good):
        @override
        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in list(texts)[:-1]]

    class Ragged(Good):
        @override
        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0] if index == 0 else [1.0, 0.0, 0.0] for index, _ in enumerate(texts)]

    class NoneBatch(Good):
        @override
        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return cast(list[list[float]], None)

    class ZeroVector(Good):
        @override
        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return [[0.0, 0.0] for _ in texts]

    for provider in (Short(), Ragged(), NoneBatch()):
        with pytest.raises(ValueError, match="inconsistent chunk embeddings"):
            attach_embeddings(view, provider)
    with pytest.raises(ValueError, match="finite, nonzero norm"):
        attach_embeddings(view, ZeroVector())
    assert not any("semantic_vector" in node.props for node in view.nodes().values())
    assert "embedding_model" not in revision_of(view)[1].props

    indexed = attach_embeddings(view, Good())

    class WrongProvider(Good):
        provider = "other"

    class WrongModel(Good):
        model = "other"

    with pytest.raises(ValueError, match="must match"):
        search(indexed, "q", WrongProvider(), top_k=1)
    with pytest.raises(ValueError, match="must match"):
        search(indexed, "q", WrongModel(), top_k=1)

    class WrongDimensions(Good):
        @override
        def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0, 0.0] for _ in texts]

    with pytest.raises(ValueError, match="dimensions differ"):
        search(indexed, "q", WrongDimensions(), top_k=1)


def test_retrieval_stable_ties_and_bounded_reranking(tmp_path: Path) -> None:
    chunks = [
        ("docs/b.py", 0, 1, 1, "same", None),
        ("docs/a.py", 0, 1, 1, "same", None),
        ("docs/c.py", 0, 1, 1, "other", "context c"),
        ("docs/d.py", 0, 1, 1, "last", None),
    ]
    view, _root = _snapshot_view(tmp_path, chunks=chunks)

    class Provider:
        provider = "fixture"
        model = "fixture-1"

        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            vectors: list[list[float]] = []
            for text in texts:
                if text.endswith("same") or text == "same":
                    vectors.append([1.0, 0.0])
                elif text.endswith("other"):
                    vectors.append([0.6, 0.8])
                else:
                    vectors.append([0.0, 1.0])
            return vectors

        def embed_document_groups(
            self, groups: Sequence[Sequence[str]]
        ) -> list[list[float]]:
            return self.embed_documents([text for group in groups for text in group])

        def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

    class Reranker:
        def __init__(self) -> None:
            self.calls: list[tuple[str, list[str], int]] = []

        def rank(
            self, query: str, candidates: Sequence[str], *, top_k: int
        ) -> list[int]:
            self.calls.append((query, list(candidates), top_k))
            return list(reversed(range(top_k)))

    indexed = attach_embeddings(view, Provider())
    hits = search(indexed, "q", Provider(), top_k=3)
    assert [hit["path"] for hit in hits] == [
        "docs/a.py",
        "docs/b.py",
        "docs/c.py",
    ]
    assert [hit["cosine_score"] for hit in hits] == [1.0, 1.0, 0.6]
    reranker = Reranker()
    reranked = search(indexed, "q", Provider(), top_k=2, reranker=reranker)
    assert reranker.calls == [("q", ["same", "same"], 2)]
    assert reranked == hits[:2][::-1]
    assert len(reranked) == 2


def test_failed_indexing_leaves_existing_target_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    view, _root = _snapshot_view(
        tmp_path,
        chunks=[
            ("docs/a.py", 0, 1, 2, "a", None),
            ("docs/b.py", 0, 1, 2, "b", None),
        ],
    )
    store, base, _ref = _publish(tmp_path, view)
    target = tmp_path / "semantic.rl"
    store.publish(GraphSnapshot.from_graph(view), SnapshotTarget(target))
    before = target.read_bytes()

    class BadEmbedder:
        provider = "fixture"
        model = "fixture-1"

        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0]]

    def _bad_embedder(*_args: object, **_kwargs: object) -> BadEmbedder:
        return BadEmbedder()

    with pytest.raises(ValueError, match="inconsistent chunk embeddings"):
        retrieval_cli.main(
            [
                "index",
                "--base",
                str(base),
                "--target",
                str(target),
                "--provider",
                "fixture",
                "--model",
                "fixture-1",
                "--dimensions",
                "2",
            ],
            graph_store=store,
            embedder_factory=_bad_embedder,
        )
    assert target.read_bytes() == before
    capsys.readouterr()


def test_forwarders_and_retired_embed_writer() -> None:
    from cerberus_bench.reflex import evidence, retrieval
    from cerberus_bench.reflex.cli import capture, retrieve

    assert evidence.main is capture.main
    assert retrieval.main is retrieve.main
    assert importlib.util.find_spec("cerberus_bench.reflex.embed") is None
