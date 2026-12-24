"""Full local rebuild and revision-scoped optional Reflex stages."""

import hashlib
import json
from pathlib import Path

import pytest
from cerberus_bench.reflex import build, pipeline, publish
from cerberus_bench.reflex.app.evidence import (
    apply_proposal,
    apply_signatures,
    apply_trace,
    revision_of,
)
from cerberus_bench.reflex.app.retrieval import attach_embeddings, search
from cerberus_bench.reflex.cli import capture as evidence_cli
from cerberus_bench.reflex.cli import retrieve as retrieval_cli
from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import UpsertEdge, UpsertNode
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index


@pytest.fixture
def replay_inputs(tmp_path):
    root = FIXTURE.resolve()
    index = tmp_path / "index.scip"
    write_index(index, make_index(root))
    script = tmp_path / "lsp.json"
    script.write_text("{}", encoding="utf-8")
    return root, index, script


def load(path):
    with RelateDriver.connect(path) as db:
        return publish.read_view(db)


def test_legacy_revision_can_capture_runtime_evidence_until_sources_change(tmp_path):
    source = tmp_path / "module.py"
    source.write_text("answer = 42\n", encoding="utf-8")
    path = source.as_posix()
    digest = hashlib.sha256(json.dumps(path).encode("utf-8"))
    digest.update(hashlib.sha256(source.read_bytes()).digest())
    view = GraphView.empty().apply(
        UpsertNode(("File", path), frozenset({"File"}), {"path": path, "relative_path": source.name}),
        UpsertNode(("ReflexRevision", "old"), frozenset({"ReflexRevision"}), {
            "revision": "old", "source_fingerprint": digest.hexdigest(), "root": tmp_path.as_posix(),
        }),
    )
    database = tmp_path / "legacy.rl"
    artifact = tmp_path / "capture.json"
    publish.publish_view(view, database)
    args = ["capture", "--base", str(database), "--out", str(artifact), "--signatures"]
    assert evidence_cli.main(args) == 0
    original = artifact.read_bytes()
    assert json.loads(original)["revision"] == "old"
    source.write_text("answer = 43\n", encoding="utf-8")
    with pytest.raises(ValueError, match="source files differ"):
        evidence_cli.main(args)
    assert artifact.read_bytes() == original


@pytest.fixture
def base(tmp_path, replay_inputs):
    root, index, script = replay_inputs
    target = tmp_path / "base.rl"
    measure = tmp_path / "base.json"
    assert (
        build.main(
            [
                "--root",
                str(root),
                "--scip",
                str(index),
                "--lsp-script",
                str(script),
                "--target",
                str(target),
                "--measure",
                str(measure),
                "--write",
            ]
        )
        == 0
    )
    assert json.loads(measure.read_text())["base_queryable_seconds"] > 0
    return target


def test_full_rebuild_is_replayable(base, replay_inputs):
    root, index_path, script = replay_inputs
    index = PyreflyScipDecoder().decode(index_path, expected_root=root)
    view, times = pipeline.rebuild(
        root,
        index,
        lambda: ScriptedLsp(script),
        parallel=True,
    )
    stamped, _ = pipeline.stamp_revision(view, root)
    assert publish.normalize_view(stamped) == publish.normalize_view(load(base))
    assert set(times) >= {
        "references",
        "stubresolve",
        "structure",
        "chunks",
        "context",
        "cpg",
        "verify",
    }
    assert {e.type for e in view.edges().values()} >= {
        "CALLS",
        "IMPORTS",
        "CHUNK_OF",
        "INHERITS",
    }
    assert any("signature" in n.props for n in view.nodes().values())


def test_trace_replay_is_revision_scoped_and_preserves_base(base, tmp_path):
    view = load(base)
    _, rev = revision_of(view)
    assert rev.props["runtime_status"] == "pending"
    root = Path(rev.props["root"])
    row = {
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
    artifact = {"revision": rev.props["revision"], "rows": [row]}
    trace = tmp_path / "trace.json"
    trace.write_text(json.dumps(artifact))
    out = tmp_path / "runtime.rl"
    assert (
        evidence_cli.main(
            ["apply", "--base", str(base), "--target", str(out), "--trace", str(trace)]
        )
        == 0
    )
    updated = load(out)
    assert revision_of(updated)[1].props["runtime_status"] == "observed"
    assert revision_of(load(base))[1].props["runtime_status"] == "pending"
    assert [
        e.props["hits"] for e in updated.edges().values() if e.type == "CALLS_RUNTIME"
    ] == [2]
    assert publish.normalize_view(
        apply_trace(updated, artifact)
    ) == publish.normalize_view(updated)
    unresolved = apply_trace(
        view, artifact | {"rows": [row | {"callee_name": "missing"}]}
    )
    assert revision_of(unresolved)[1].props["runtime_status"] == "unresolved"
    assert not any(e.type == "CALLS_RUNTIME" for e in unresolved.edges().values())
    with pytest.raises(ValueError, match="revision"):
        evidence_cli.main(
            [
                "apply",
                "--base",
                str(base),
                "--target",
                str(out),
                "--trace",
                str(_wrong_revision(trace, artifact)),
            ]
        )
    assert publish.normalize_view(load(out)) == publish.normalize_view(updated)


def _wrong_revision(path, artifact):
    path.write_text(json.dumps(artifact | {"revision": "other"}))
    return path


def test_proposal_abstains_and_inference_keeps_evidence(base, tmp_path):
    view = load(base)
    _, rev = revision_of(view)
    nodes = [key for key, node in view.nodes().items() if "Function" in node.labels]
    artifact = {
        "revision": rev.props["revision"],
        "evidence": {"ev:1": {"path": "alpha.py", "line": 8}},
    }
    assert (
        apply_proposal(view, artifact | {"proposal": {"verdict": "ABSTAIN"}})
        is view
    )
    recommendation = artifact | {
        "proposal": {
            "verdict": "RECOMMEND",
            "subject": nodes[0],
            "object": nodes[1],
            "predicate": "MAY_CALL",
            "evidence": ["ev:1"],
            "counterevidence": [],
        }
    }
    out = apply_proposal(view, recommendation)
    assert len(out.edges()) == len(view.edges()) + 1
    edge = next(e for e in out.edges().values() if e.type == "INFERRED_RELATIONSHIP")
    assert edge.props["status"] == "inferred"
    publish.publish_view(out, tmp_path / "proposal.rl")
    saved = load(tmp_path / "proposal.rl")
    assert publish.normalize_view(saved) == publish.normalize_view(out)
    assert publish.normalize_view(
        apply_proposal(saved, recommendation)
    ) == publish.normalize_view(saved)
    payload = saved.nodes()[("ReflexEvidence", edge.props["evidence_id"])].props[
        "payload"
    ]
    assert json.loads(payload)["evidence"]["ev:1"]["line"] == 8


def test_delayed_runtime_signatures_drive_existing_arity_audit(base):
    view = load(base)
    _, rev = revision_of(view)
    start = next(k for k, n in view.nodes().items() if "Function" in n.labels)
    target = ("ExternalFunction", "test.callable")
    view = view.apply(
        UpsertNode(
            target,
            frozenset({"ExternalFunction"}),
            {"name": "callable", "qualified_name": target[1]},
        ),
        UpsertEdge(
            ("CALLS_EXTERNAL", start, target),
            "CALLS_EXTERNAL",
            start,
            target,
            {
                "arg_count": 2,
                "line_number": 11,
                "call_col": 3,
                "source": "fixture",
            },
        ),
    )
    artifact = {
        "revision": rev.props["revision"],
        "signatures": {
            target[1]: {
                "runtime_params": ["x"],
                "runtime_arity": 1,
                "runtime_status": "ok",
                "runtime_sig_spec": '[{"name":"x","kind":"pos_or_kw","default":false}]',
            },
        },
    }
    enriched = apply_signatures(view, artifact)
    edge = next(e for e in enriched.edges().values() if e.type == "CALLS_EXTERNAL")
    assert edge.props["arity_check"] == "POSITIONAL"


def test_optional_semantic_index_and_query(base, tmp_path, monkeypatch, capsys):
    class Embedder:
        provider = "fixture"
        model = "fixture-1"

        def embed_documents(self, documents):
            return [[1.0, float(i)] for i, _ in enumerate(documents)]

        def embed_document_groups(self, groups):
            return self.embed_documents([text for group in groups for text in group])

        def embed_queries(self, queries):
            return [[1.0, 0.0] for _ in queries]

    class Reranker:
        def rank(self, query, candidates, *, top_k):
            return list(reversed(range(top_k)))

    view = load(base)
    assert "embedding_model" not in revision_of(view)[1].props
    index = attach_embeddings(view, Embedder())
    target = tmp_path / "semantic.rl"
    publish.publish_view(index, target)
    stored = load(target)
    hits = search(stored, "helper", Embedder(), top_k=2)
    assert hits[0]["cosine_score"] == 1.0
    assert (
        search(stored, "helper", Embedder(), top_k=2, reranker=Reranker())
        == hits[::-1]
    )
    monkeypatch.setattr(
        retrieval_cli,
        "build_embedding_provider",
        lambda *args, **kwargs: Embedder(),
    )
    monkeypatch.setattr(retrieval_cli, "LiveReranker", lambda _: Reranker())
    assert (
        retrieval_cli.main(
            [
                "query",
                "--base",
                str(target),
                "--top-k",
                "2",
                "--rerank",
                "fixture",
                "helper",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["hits"] == hits[::-1]
