"""Slice 4: snapshot-backed evidence capture/apply and semantic retrieval."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex.app.retrieval import attach_embeddings, search
from cerberus_bench.reflex.cli import capture as capture_cli
from cerberus_bench.reflex.cli import retrieve as retrieval_cli

evidence_cli = capture_cli
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.evaluation import pinned_comparison_inputs
from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot, SnapshotRef, SnapshotTarget
from test_reflex_pilot_local import FIXTURE

WORKLOAD = Path(__file__).parent / "fixtures" / "reflex_comparison_workload"
REVISION = "6c2a83d880b440be7773486fac24b608b7e4e3ef5567b0d483b42ea66bf6613c"
ROOT = FIXTURE.resolve()
FINGERPRINT = "fd2e959f44b9f75c03f08f1a28e4296dad57c6fa695409490660de93c90b95e3"


def _build_published_base(out_dir: Path) -> tuple[Path, SnapshotRef, str]:
    inputs = pinned_comparison_inputs(
        WORKLOAD, ROOT, out_dir / "inputs", decoder=PyreflyScipDecoder()
    )
    def _lsp_factory() -> ScriptedLsp:
        return ScriptedLsp(inputs.lsp_script)

    view, _ = pipeline.rebuild(
        inputs.root,
        inputs.index,
        _lsp_factory,
        parallel=False,
    )
    stamped, revision = pipeline.stamp_revision(view, inputs.root)
    base = out_dir / "base.rl"
    store = RelateStore()
    ref = store.publish(GraphSnapshot.from_graph(stamped), SnapshotTarget(base))
    return base, ref, revision


@pytest.fixture(scope="module")
def published_base(
    tmp_path_factory: pytest.TempPathFactory, replay_typeshed: None
) -> tuple[Path, SnapshotRef, str]:
    out_dir = tmp_path_factory.mktemp("slice4-base")
    return _build_published_base(out_dir)


def _trace_artifact() -> dict[str, Any]:
    return {
        "revision": REVISION,
        "rows": [
            {
                "caller_path": (ROOT / "alpha.py").as_posix(),
                "caller_name": "caller_one",
                "caller_line": 7,
                "callee_path": (ROOT / "beta.py").as_posix(),
                "callee_name": "helper",
                "callee_line": 4,
                "call_line": 8,
                "call_col": 11,
                "hits": 2,
            },
            {
                "caller_path": (ROOT / "alpha.py").as_posix(),
                "caller_name": "caller_one",
                "caller_line": 7,
                "callee_path": (ROOT / "beta.py").as_posix(),
                "callee_name": "missing",
                "callee_line": 4,
                "call_line": 9,
                "call_col": 3,
                "hits": 1,
            },
        ],
        "workload": ["pytest", "tests", "-q"],
        "exit_code": 0,
    }


def test_baseline_evidence_enrichment_matches_recorded_fixture(
    published_base: tuple[Path, Any, str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from cerberus_bench.reflex import evidence  # noqa: F401 - importability forwarder

    from cerberus_bench.reflex.app.evidence import revision_of

    base, ref, revision = published_base
    assert revision == REVISION
    assert ref.artifact_id
    trace = tmp_path / "trace.json"
    artifact = _trace_artifact()
    trace.write_text(json.dumps(artifact), encoding="utf-8")
    artifact_payload = json.dumps(artifact, sort_keys=True, ensure_ascii=False)
    evidence_id = f"runtime:{hashlib.sha256(artifact_payload.encode('utf-8')).hexdigest()}"
    target = tmp_path / "enriched.rl"
    rc = evidence_cli.main(
        ["apply", "--base", str(base), "--target", str(target), "--trace", str(trace)]
    )
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 0
    assert set(payload) == {"evidence_queryable_seconds"}
    assert payload["evidence_queryable_seconds"] >= 0

    store = RelateStore()
    opened = store.open(store.reference_for_path(target))
    revisions = [
        node
        for node in opened.nodes().values()
        if "ReflexRevision" in node.labels
    ]
    assert len(revisions) == 1
    assert revisions[0].props == {
        "revision": REVISION,
        "root": ROOT.as_posix(),
        "source_fingerprint": FINGERPRINT,
        "runtime_status": "unresolved",
    }
    runtime_edges = [
        (key, edge)
        for key, edge in opened.edges().items()
        if edge.type == "CALLS_RUNTIME"
    ]
    assert len(runtime_edges) == 1
    key, edge = runtime_edges[0]
    alpha = (ROOT / "alpha.py").as_posix()
    beta = (ROOT / "beta.py").as_posix()

    def function_key(name: str, path: str, line: int) -> object:
        matches = [
            node_key
            for node_key, node in opened.nodes().items()
            if "Function" in node.labels
            and node.props["name"] == name
            and node.props["path"] == path
            and node.props["line_number"] == line
        ]
        assert len(matches) == 1
        return matches[0]

    caller_key = function_key("caller_one", alpha, 7)
    callee_key = function_key("helper", beta, 4)
    # Snapshot read-back keys edges by (type, start, end, ordinal); the
    # writer's evidence-scoped key survives only inside the properties.
    assert key == ("CALLS_RUNTIME", caller_key, callee_key, 0)
    assert edge.start == caller_key
    assert edge.end == callee_key
    assert edge.props["evidence_id"] == evidence_id
    assert edge.props["line_number"] == 8
    assert edge.props["call_col"] == 11
    assert edge.props == {
        "line_number": 8,
        "call_col": 11,
        "hits": 2,
        "source": "sys.monitoring",
        "callee_name": "helper",
        "observations": 1,
        "run_id": evidence_id,
        "evidence_id": evidence_id,
        "revision": REVISION,
    }
    evidence_nodes = [
        (key, node)
        for key, node in opened.nodes().items()
        if "ReflexEvidence" in node.labels
    ]
    assert len(evidence_nodes) == 1
    evidence_key, evidence_node = evidence_nodes[0]
    assert evidence_key == ("ReflexEvidence", evidence_id)
    assert {k: v for k, v in evidence_node.props.items() if k != "payload"} == {
        "id": evidence_id,
        "kind": "runtime",
        "revision": REVISION,
        "runtime_status": "unresolved",
        "unresolved_count": 1,
    }
    assert json.loads(str(evidence_node.props["payload"])) == _trace_artifact()


def test_baseline_semantic_index_and_query_match_recorded_results(
    published_base: tuple[Path, Any, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    base, _, _ = published_base
    trace = tmp_path / "trace.json"
    trace.write_text(json.dumps(_trace_artifact()), encoding="utf-8")
    enriched = tmp_path / "enriched.rl"
    assert evidence_cli.main(
        ["apply", "--base", str(base), "--target", str(enriched), "--trace", str(trace)]
    ) == 0
    capsys.readouterr()

    class Embedder:
        provider = "fixture"
        model = "fixture-1"

        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, float(i)] for i, _ in enumerate(texts)]

        def embed_document_groups(
            self, groups: Sequence[Sequence[str]]
        ) -> list[list[float]]:
            return self.embed_documents([text for group in groups for text in group])

        def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

    class Reranker:
        def rank(
            self, query: str, candidates: Sequence[str], *, top_k: int
        ) -> list[int]:
            return list(reversed(range(top_k)))

    store = RelateStore()
    reader = store.open(store.reference_for_path(enriched))
    indexed = attach_embeddings(reader, Embedder())
    indexed_path = tmp_path / "semantic.rl"
    store.publish(GraphSnapshot.from_graph(indexed), SnapshotTarget(indexed_path))
    opened = store.open(store.reference_for_path(indexed_path))
    rev = next(
        node for node in opened.nodes().values() if "ReflexRevision" in node.labels
    )
    assert rev.props == {
        "revision": REVISION,
        "root": ROOT.as_posix(),
        "source_fingerprint": FINGERPRINT,
        "runtime_status": "unresolved",
        "embedding_provider": "fixture",
        "embedding_model": "fixture-1",
        "embedding_dimensions": 2,
    }

    hits = search(opened, "helper", Embedder(), top_k=3)
    assert [hit["cosine_score"] for hit in hits] == [
        1.0,
        0.7071067811865475,
        0.4472135954999579,
    ]
    assert [hit["path"] for hit in hits] == [
        (ROOT / name).as_posix() for name in ("alpha.py", "beta.py", "gamma.py")
    ]
    reranked = search(
        opened, "helper", Embedder(), top_k=3, reranker=Reranker()
    )
    assert reranked == hits[::-1]

    def _embedder_factory(*_args: object, **_kwargs: object) -> Embedder:
        return Embedder()

    def _reranker_factory(_model: str) -> Reranker:
        return Reranker()

    monkeypatch.setattr(
        retrieval_cli,
        "build_embedding_provider",
        _embedder_factory,
    )
    monkeypatch.setattr(retrieval_cli, "LiveReranker", _reranker_factory)
    rc = retrieval_cli.main(
        [
            "query",
            "--base",
            str(indexed_path),
            "--top-k",
            "3",
            "--rerank",
            "fixture",
            "helper",
        ]
    )
    query_payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 0
    assert set(query_payload) == {"semantic_query_seconds", "hits"}
    assert query_payload["semantic_query_seconds"] >= 0
    assert query_payload["hits"] == hits[::-1]

    monkeypatch.setattr(
        retrieval_cli,
        "build_embedding_provider",
        _embedder_factory,
    )
    rc = retrieval_cli.main(
        [
            "index",
            "--base",
            str(enriched),
            "--target",
            str(tmp_path / "semantic2.rl"),
            "--provider",
            "fixture",
            "--model",
            "fixture-1",
            "--dimensions",
            "2",
        ]
    )
    index_payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 0
    assert set(index_payload) == {"semantic_queryable_seconds"}
    assert index_payload["semantic_queryable_seconds"] >= 0


def test_baseline_documented_module_commands_are_forwarders(
    published_base: tuple[Path, Any, str], tmp_path: Path
) -> None:
    base, _, _ = published_base
    for module in ("evidence", "retrieval"):
        result = subprocess.run(
            [sys.executable, "-m", f"cerberus_bench.reflex.{module}", "--help"],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert "capture" in result.stdout or "index" in result.stdout
    assert base.is_file()
