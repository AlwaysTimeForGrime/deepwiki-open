"""Full local rebuild and revision-scoped optional Reflex stages."""

import json
from pathlib import Path

import pytest
from cerberus_bench.reflex import build, evidence, pipeline, publish, retrieval
from cerberus_bench.reflex.lsp_script import ScriptedLsp
from cerberus_bench.reflex.relate_session import connect
from cerberus_bench.reflex.view import UpsertEdge, UpsertNode
from test_reflex_pilot_local import FIXTURE, make_index


@pytest.fixture
def replay_inputs(tmp_path):
    root = FIXTURE.resolve()
    index = tmp_path / "index.scip"
    index.write_bytes(make_index(root).SerializeToString())
    script = tmp_path / "lsp.json"
    script.write_text("{}", encoding="utf-8")
    return root, index, script


def load(path):
    with connect(path) as db:
        return publish.read_view(db)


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
    root, index, script = replay_inputs
    view, times = pipeline.rebuild(
        root, index, lambda: ScriptedLsp(script), parallel=True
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
    _, rev = evidence.revision_of(view)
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
        evidence.main(
            ["apply", "--base", str(base), "--target", str(out), "--trace", str(trace)]
        )
        == 0
    )
    updated = load(out)
    assert evidence.revision_of(updated)[1].props["runtime_status"] == "observed"
    assert evidence.revision_of(load(base))[1].props["runtime_status"] == "pending"
    assert [
        e.props["hits"] for e in updated.edges().values() if e.type == "CALLS_RUNTIME"
    ] == [2]
    assert publish.normalize_view(
        evidence.apply_trace(updated, artifact)
    ) == publish.normalize_view(updated)
    unresolved = evidence.apply_trace(
        view, artifact | {"rows": [row | {"callee_name": "missing"}]}
    )
    assert evidence.revision_of(unresolved)[1].props["runtime_status"] == "unresolved"
    assert not any(e.type == "CALLS_RUNTIME" for e in unresolved.edges().values())
    with pytest.raises(ValueError, match="revision"):
        evidence.main(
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
    _, rev = evidence.revision_of(view)
    nodes = [key for key, node in view.nodes().items() if "Function" in node.labels]
    artifact = {
        "revision": rev.props["revision"],
        "evidence": {"ev:1": {"path": "alpha.py", "line": 8}},
    }
    assert (
        evidence.apply_proposal(view, artifact | {"proposal": {"verdict": "ABSTAIN"}})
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
    out = evidence.apply_proposal(view, recommendation)
    assert len(out.edges()) == len(view.edges()) + 1
    edge = next(e for e in out.edges().values() if e.type == "INFERRED_RELATIONSHIP")
    assert edge.props["status"] == "inferred"
    publish.publish_view(out, tmp_path / "proposal.rl")
    saved = load(tmp_path / "proposal.rl")
    assert publish.normalize_view(saved) == publish.normalize_view(out)
    assert publish.normalize_view(
        evidence.apply_proposal(saved, recommendation)
    ) == publish.normalize_view(saved)
    payload = saved.nodes()[("ReflexEvidence", edge.props["evidence_id"])].props[
        "payload"
    ]
    assert json.loads(payload)["evidence"]["ev:1"]["line"] == 8


def test_delayed_runtime_signatures_drive_existing_arity_audit(base):
    view = load(base)
    _, rev = evidence.revision_of(view)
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
    enriched = evidence.apply_signatures(view, artifact)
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
    assert "embedding_model" not in evidence.revision_of(view)[1].props
    index = retrieval.attach_embeddings(view, Embedder())
    target = tmp_path / "semantic.rl"
    publish.publish_view(index, target)
    stored = load(target)
    hits = retrieval.search(stored, "helper", Embedder(), top_k=2)
    assert hits[0]["cosine_score"] == 1.0
    assert (
        retrieval.search(stored, "helper", Embedder(), top_k=2, reranker=Reranker())
        == hits[::-1]
    )
    monkeypatch.setattr(
        retrieval, "build_embedding_provider", lambda *args, **kwargs: Embedder()
    )
    monkeypatch.setattr(retrieval, "LiveReranker", lambda _: Reranker())
    assert (
        retrieval.main(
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
