"""Contract tests for the workflow kernel, recipe compiler, and decider node."""

from __future__ import annotations

import csv
import json
import subprocess
from pathlib import Path

import pytest

from deepwiki_bench.cli import CliError, Settings, _compile_recipe
from deepwiki_bench.providers.live_transports import (
    DecisionScore,
    ProviderAuthError,
    _extract_prob,
)
from deepwiki_bench.runio import resolve_run_artifact
from deepwiki_bench.workflow import (
    BenchWorkflow,
    DeciderNode,
    FunctionNode,
    GenerateNode,
    PurityNode,
    RerankNode,
    RetrieveNode,
    RunContext,
    WorkflowEdge,
    WorkflowRunError,
)


class FakeEmbedder:
    requests = 0
    input_tokens = 0

    def embed_document_groups(self, groups):
        self.requests += 1
        return [[1.0, 0.0, 0.0] for group in groups for _ in group]

    def embed_documents(self, texts):
        self.requests += 1
        return [[1.0, 0.0, 0.0] for _ in texts]

    def embed_queries(self, texts):
        self.requests += 1
        return [[1.0, 0.0, 0.0] for _ in texts]


class FakeReranker:
    requests = 0
    input_tokens = 0

    def rank(self, query, candidates, *, top_k=None):
        self.requests += 1
        return list(range(len(candidates)))


class FakeDecider:
    def __init__(self) -> None:
        self.requests = 0
        self.input_tokens = 0

    def decide_pointwise(self, query, candidates, *, prompt_template):
        self.requests += len(candidates)
        self.input_tokens += len(candidates) * 40
        return [
            DecisionScore(score=0.95 if "alpha" in candidate else 0.10, tokens=40)
            for candidate in candidates
        ]

    def decide_packed(self, query, groups, *, prompt_template):
        output = []
        for group in groups:
            self.requests += 1
            self.input_tokens += len(group) * 35
            output.append(
                [
                    DecisionScore(
                        score=0.95 if "alpha" in candidate else 0.10,
                        tokens=35,
                    )
                    for candidate in group
                ]
            )
        return output


@pytest.fixture()
def rendered_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.rs").write_text(
        "/// Alpha function.\nfn alpha() { let x = 1; }\n\n"
        "/// Beta function.\nfn beta() { let y = 2; }\n",
        encoding="utf-8",
    )
    questions = tmp_path / "questions.json"
    questions.write_text(
        json.dumps(
            [
                {
                    "query": "where is alpha",
                    "file": "lib.rs",
                    "doc_start": 1,
                    "start": 2,
                    "end": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    return repo, questions


def _context(repo: Path, questions: Path, out_dir: Path, **providers) -> RunContext:
    return RunContext(
        repo=repo,
        questions=questions,
        out_dir=out_dir,
        providers=dict(providers),
    )


def test_extract_prob_reads_perplexity_answers_schema():
    body = {
        "answers": {"relevant": {"type": "noul", "noul": 0.87}},
        "usage": {"input_tokens": 12},
    }
    assert _extract_prob(body, "relevant") == 0.87

    with pytest.raises(Exception, match="out of range"):
        _extract_prob(
            {"answers": {"relevant": {"type": "noul", "noul": 1.5}}},
            "relevant",
        )


def test_generate_to_decider_rejected_at_construction():
    with pytest.raises(ValueError, match="requires ranked input"):
        BenchWorkflow(
            name="invalid_gen_decider",
            nodes=(
                RetrieveNode(id="ret"),
                GenerateNode(id="gen"),
                DeciderNode(id="dec"),
            ),
        )


def test_ret_decider_rerank_chain_and_artifacts(
    rendered_repo: tuple[Path, Path], tmp_path: Path
):
    repo, questions = rendered_repo
    workflow = BenchWorkflow(
        name="decider_chain",
        nodes=(
            RetrieveNode(id="ret", budget=25, top_k=10),
            DeciderNode(
                id="dec",
                provider="local",
                model="pplx-decider-v1.3",
                mode="packed",
                top_k=10,
                pack_size=1,
                min_score=0.5,
            ),
            RerankNode(id="rr", top_k=5),
        ),
    )
    ctx = _context(
        repo,
        questions,
        tmp_path / "runs",
        ret=FakeEmbedder(),
        dec=FakeDecider(),
        rr=FakeReranker(),
    )
    result = workflow.run(ctx)

    assert result.status == "succeeded"
    decider = result.outputs["dec"]
    assert decider.usage.requests >= 2
    assert decider.usage.input_tokens > 0
    assert decider.usage.cost_usd == 0.0

    with (decider.run_dir / "metrics.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        for row in csv.DictReader(handle):
            float(row["ci_low"])
            float(row["ci_high"])

    decisions_path = decider.run_dir / "decisions.jsonl"
    assert decisions_path.is_file()
    rows = [
        json.loads(line)
        for line in decisions_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) >= 2
    expected = {
        "query_id",
        "candidate_index",
        "file",
        "start_line",
        "end_line",
        "chunk_sha256",
        "original_rank",
        "new_rank",
        "kept",
        "score",
        "pack_index",
        "tokens",
        "prompt_digest",
    }
    assert expected <= set(rows[0])
    assert all(len(row["chunk_sha256"]) == 64 for row in rows)
    assert all(row["pack_index"] is not None for row in rows)
    assert all("\\" not in row["file"] for row in rows)
    assert all((row["score"] >= 0.5) == row["kept"] for row in rows)

    kept = [row for row in rows if row["kept"]]
    dropped = [row for row in rows if not row["kept"]]
    assert kept
    assert dropped
    assert sorted(row["new_rank"] for row in kept) == list(
        range(1, len(kept) + 1)
    )
    assert all(row["new_rank"] is None for row in dropped)

    assert resolve_run_artifact(decider.run_dir, "queries.jsonl").is_file()
    assert resolve_run_artifact(decider.run_dir, "chunks.jsonl").is_file()


def test_decider_missing_key_fails_preflight_before_retrieval(
    rendered_repo: tuple[Path, Path], tmp_path: Path, monkeypatch
):
    repo, questions = rendered_repo
    monkeypatch.delenv("PERPLEXITY_API_KEY", raising=False)
    embedder = FakeEmbedder()
    workflow = BenchWorkflow(
        name="preflight_auth",
        nodes=(
            RetrieveNode(id="ret"),
            DeciderNode(id="dec", provider="perplexity"),
        ),
    )
    ctx = _context(repo, questions, tmp_path / "runs", ret=embedder)

    with pytest.raises(ProviderAuthError, match="PERPLEXITY_API_KEY"):
        workflow.run(ctx)

    assert embedder.requests == 0


def test_decider_records_partial_usage_when_mid_query_pack_fails(
    rendered_repo: tuple[Path, Path], tmp_path: Path
):
    repo, questions = rendered_repo

    class FailingSecondPackDecider:
        calls = 0

        def decide_pointwise(self, query, candidates, *, prompt_template):
            raise NotImplementedError

        def decide_packed(self, query, groups, *, prompt_template):
            self.calls += 1
            if self.calls == 1:
                return [
                    [DecisionScore(score=0.9, tokens=50) for _ in groups[0]]
                ]
            raise RuntimeError("pack 2 boom")

    workflow = BenchWorkflow(
        name="partial_pack_fail",
        nodes=(
            RetrieveNode(id="ret", budget=25, top_k=10),
            DeciderNode(
                id="dec",
                provider="perplexity",
                model="pplx-decider-v1.3",
                mode="packed",
                pack_size=1,
            ),
        ),
    )
    ctx = _context(
        repo,
        questions,
        tmp_path / "runs",
        ret=FakeEmbedder(),
        dec=FailingSecondPackDecider(),
    )

    with pytest.raises(WorkflowRunError, match="pack 2 boom"):
        workflow.run(ctx)

    decider_dirs = list((tmp_path / "runs").rglob("*-decider-*"))
    assert len(decider_dirs) == 1
    manifest = json.loads(
        (decider_dirs[0] / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["status"] == "failed"
    assert manifest["usage"]["requests"] == 1
    assert manifest["usage"]["input_tokens"] == 50
    assert manifest["usage"]["cost_usd"] > 0.0


def test_plan_propagates_across_retrieve_rerank_purity_and_decider(
    rendered_repo: tuple[Path, Path], tmp_path: Path, monkeypatch
):
    repo, questions = rendered_repo
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    monkeypatch.delenv("PERPLEXITY_API_KEY", raising=False)
    ctx = RunContext(
        repo=repo, questions=questions, out_dir=tmp_path / "runs"
    )

    direct = BenchWorkflow(
        name="direct_plan",
        nodes=(
            RetrieveNode(id="ret", budget=25, top_k=10),
            DeciderNode(
                id="dec",
                provider="perplexity",
                model="pplx-decider-v1.3",
                mode="packed",
                top_k=10,
                pack_size=1,
            ),
        ),
    )
    plan = direct.plan(ctx)
    ret_plan = next(node for node in plan.nodes if node.node_id == "ret")
    dec_plan = next(node for node in plan.nodes if node.node_id == "dec")

    assert ret_plan.estimated_queries == 1
    assert ret_plan.estimated_top_k == 2
    assert ret_plan.avg_chunk_tokens > 0

    assert dec_plan.estimated_queries == ret_plan.estimated_queries
    assert dec_plan.estimated_top_k == min(10, ret_plan.estimated_top_k)
    assert dec_plan.avg_chunk_tokens == ret_plan.avg_chunk_tokens
    assert dec_plan.requests >= 2
    assert dec_plan.input_tokens > 0
    assert dec_plan.price_available is True
    assert dec_plan.estimated_cost_usd > 0.0
    assert plan.total_upper_usd > plan.total_cost_usd

    reranked = BenchWorkflow(
        name="rerank_plan",
        nodes=(
            RetrieveNode(id="ret", budget=25, top_k=10),
            RerankNode(id="rr", top_k=1),
            DeciderNode(
                id="dec",
                provider="perplexity",
                model="pplx-decider-v1.3",
                mode="packed",
                top_k=10,
                pack_size=1,
            ),
        ),
    )
    plan = reranked.plan(ctx)
    ret_plan = next(node for node in plan.nodes if node.node_id == "ret")
    rerank_plan = next(node for node in plan.nodes if node.node_id == "rr")
    dec_plan = next(node for node in plan.nodes if node.node_id == "dec")

    assert rerank_plan.estimated_queries == ret_plan.estimated_queries
    assert rerank_plan.estimated_top_k == min(1, ret_plan.estimated_top_k)
    assert rerank_plan.avg_chunk_tokens == ret_plan.avg_chunk_tokens
    assert dec_plan.estimated_queries == rerank_plan.estimated_queries
    assert dec_plan.estimated_top_k == min(10, rerank_plan.estimated_top_k)
    assert dec_plan.avg_chunk_tokens == rerank_plan.avg_chunk_tokens

    purified = BenchWorkflow(
        name="purity_plan",
        nodes=(
            RetrieveNode(id="ret", budget=25, top_k=10),
            PurityNode(id="pur", tokenizer="whitespace"),
            DeciderNode(
                id="dec",
                provider="perplexity",
                model="pplx-decider-v1.3",
                mode="packed",
                top_k=10,
                pack_size=1,
            ),
        ),
    )
    plan = purified.plan(ctx)
    ret_plan = next(node for node in plan.nodes if node.node_id == "ret")
    purity_plan = next(node for node in plan.nodes if node.node_id == "pur")
    dec_plan = next(node for node in plan.nodes if node.node_id == "dec")

    assert purity_plan.estimated_queries == ret_plan.estimated_queries
    assert purity_plan.estimated_top_k == ret_plan.estimated_top_k
    assert purity_plan.avg_chunk_tokens == ret_plan.avg_chunk_tokens
    assert dec_plan.estimated_queries == purity_plan.estimated_queries
    assert dec_plan.estimated_top_k == min(10, purity_plan.estimated_top_k)
    assert dec_plan.avg_chunk_tokens == purity_plan.avg_chunk_tokens


def test_kind_keyed_provider_skips_live_auth_preflight(
    tmp_path: Path, monkeypatch
):
    monkeypatch.delenv("PERPLEXITY_API_KEY", raising=False)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.rs").write_text("fn alpha() {}\n", encoding="utf-8")
    questions = tmp_path / "questions.json"
    questions.write_text(
        json.dumps(
            [
                {
                    "query": "where is alpha",
                    "file": "lib.rs",
                    "doc_start": 1,
                    "start": 1,
                    "end": 1,
                }
            ]
        ),
        encoding="utf-8",
    )
    workflow = BenchWorkflow(
        name="kind_keyed",
        nodes=(
            RetrieveNode(id="ret"),
            DeciderNode(id="dec", provider="perplexity"),
        ),
    )
    ctx = _context(
        repo,
        questions,
        tmp_path / "runs",
        **{"retrieve": FakeEmbedder(), "decider": FakeDecider()},
    )

    result = workflow.run(ctx)

    assert result.status == "succeeded"
    assert ctx.providers["ret"] is ctx.providers["retrieve"]
    assert ctx.providers["dec"] is ctx.providers["decider"]


def test_retrieval_purity_rerank_purity_chain(
    rendered_repo: tuple[Path, Path], tmp_path: Path
):
    repo, questions = rendered_repo
    workflow = BenchWorkflow(
        name="purity_chain",
        nodes=(
            RetrieveNode(id="ret", top_k=5),
            PurityNode(id="pur_before", tokenizer="whitespace"),
            RerankNode(id="rr", top_k=5),
            PurityNode(id="pur_after", tokenizer="whitespace"),
        ),
    )
    ctx = _context(
        repo,
        questions,
        tmp_path / "runs",
        ret=FakeEmbedder(),
        rr=FakeReranker(),
    )
    result = workflow.run(ctx)

    assert result.status == "succeeded"
    assert set(result.outputs) == {"ret", "pur_before", "rr", "pur_after"}
    assert resolve_run_artifact(
        Path(result.outputs["rr"].run_dir), "queries.jsonl"
    ).is_file()
    for node_id in ("pur_before", "pur_after"):
        rows = list(
            csv.DictReader(
                (Path(result.outputs[node_id].run_dir) / "metrics.csv").open(
                    encoding="utf-8", newline=""
                )
            )
        )
        assert rows
        for row in rows:
            float(row["ci_low"])
            float(row["ci_high"])
            assert not row["ci_low"].startswith("(")


def test_function_node_validation():
    with pytest.raises(ValueError, match="requires a ranked 'parent' input"):
        BenchWorkflow(
            name="orphan_ranked_fn",
            nodes=(
                FunctionNode(
                    id="fn",
                    callable_ref="deepwiki_bench.workflow:_package_version",
                    needs_ranked=True,
                ),
            ),
        )
    with pytest.raises(ValueError, match="JSON-serializable"):
        FunctionNode(
            id="fn",
            callable_ref="deepwiki_bench.workflow:_package_version",
            params={"bad_path": Path("/tmp/x")},
        )


def test_clean_repo_stays_clean_across_repeated_runs_inside_repo(
    tmp_path: Path,
):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.rs").write_text("/// Alpha.\nfn alpha() {}\n", encoding="utf-8")
    questions = tmp_path / "questions.json"
    questions.write_text(
        json.dumps(
            [
                {
                    "query": "where is alpha",
                    "file": "lib.rs",
                    "doc_start": 1,
                    "start": 2,
                    "end": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "test@example.com"],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "Test"], check=True
    )
    subprocess.run(["git", "-C", str(repo), "add", "lib.rs"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )

    workflow = BenchWorkflow(
        name="clean_check", nodes=(RetrieveNode(id="ret", top_k=1),)
    )
    out_dir = repo / "unignored_runs"

    first_ctx = _context(repo, questions, out_dir, ret=FakeEmbedder())
    first_plan = workflow.plan(first_ctx)
    first_run = workflow.run(first_ctx, plan=first_plan)

    assert first_run.input_provenance.repo_revision is not None
    assert first_run.input_provenance.repo_dirty is False
    assert first_plan.code_digest == first_run.code_digest
    assert first_plan.input_digest == first_run.input_digest

    second_ctx = _context(repo, questions, out_dir, ret=FakeEmbedder())
    second_run = workflow.run(second_ctx)

    assert second_run.input_provenance.repo_dirty is False
    assert second_run.input_provenance.repo_worktree_digest == "clean"
    assert (
        second_run.code_provenance.bench_worktree_digest
        == first_run.code_provenance.bench_worktree_digest
    )
    assert second_run.input_digest == first_run.input_digest
    assert second_run.code_digest == first_run.code_digest


def test_resolve_run_artifact_walks_parent_and_rejects_cycles(tmp_path: Path):
    root = tmp_path / "root"
    child = tmp_path / "child"
    root.mkdir()
    child.mkdir()
    (root / "queries.jsonl").write_text("{}\n", encoding="utf-8")
    (child / "manifest.json").write_text(
        json.dumps({"run_id": "child", "parent_run_id": "root"}),
        encoding="utf-8",
    )
    (root / "manifest.json").write_text(
        json.dumps({"run_id": "root", "parent_run_id": None}),
        encoding="utf-8",
    )

    assert resolve_run_artifact(child, "queries.jsonl") == root / "queries.jsonl"

    (root / "queries.jsonl").unlink()
    (root / "manifest.json").write_text(
        json.dumps({"run_id": "root", "parent_run_id": "child"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cycle"):
        resolve_run_artifact(child, "queries.jsonl")


def _settings(tmp_path: Path, recipes: dict) -> Settings:
    return Settings(
        config_path=tmp_path / "bench.toml",
        config={"recipes": recipes},
        profile="default",
        repo=tmp_path / "repo",
        runs_dir=tmp_path / "runs",
        format=None,
        json_flag=False,
        plain=True,
        color="never",
        verbose=0,
        quiet=True,
        log_file=None,
        log_json=False,
        yes=True,
        no_input=True,
        debug=False,
    )


def test_compile_legacy_stages_maps_params_and_k_alias(tmp_path: Path):
    settings = _settings(
        tmp_path,
        {
            "chain": {
                "stages": ["retrieve", "rerank", "purity"],
                "params": {"top_k": 3, "k": "1,3"},
            }
        },
    )

    compiled = _compile_recipe(settings, "chain")

    assert [node.kind for node in compiled.workflow.nodes] == [
        "retrieve",
        "rerank",
        "purity",
    ]
    assert compiled.workflow.nodes[0].top_k == 3
    assert compiled.workflow.nodes[1].top_k == 3
    assert compiled.workflow.nodes[2].k_values == (1, 3)


def test_compile_legacy_command_with_base_attaches_to_terminal(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    questions = tmp_path / "questions.json"
    questions.write_text("[]", encoding="utf-8")
    settings = _settings(
        tmp_path,
        {
            "retrieval": {
                "command": "retrieve",
                "repo": "repo",
                "questions": "questions.json",
            },
            "child": {"command": "purity", "base": "retrieval"},
        },
    )

    compiled = _compile_recipe(settings, "child")

    assert [node.kind for node in compiled.workflow.nodes] == ["retrieve", "purity"]
    assert compiled.workflow.effective_edges() == (
        WorkflowEdge(src="retrieval", dst="child", slot="parent"),
    )
    assert compiled.repo == repo.resolve()
    assert compiled.questions == questions.resolve()


def test_compile_rejects_base_with_multiple_terminals(tmp_path: Path):
    settings = _settings(
        tmp_path,
        {
            "branched_base": {
                "nodes": [
                    {"kind": "retrieve", "id": "ret"},
                    {"kind": "rerank", "id": "rr"},
                    {"kind": "generate", "id": "gen"},
                ],
                "edges": [
                    {"src": "ret", "dst": "rr", "slot": "parent"},
                    {"src": "ret", "dst": "gen", "slot": "parent"},
                ],
            },
            "child": {"command": "purity", "base": "branched_base"},
        },
    )

    with pytest.raises(CliError, match="terminal nodes"):
        _compile_recipe(settings, "child")


def test_compile_explicit_recipe_and_context_overrides(tmp_path: Path):
    (tmp_path / "repo").mkdir()
    (tmp_path / "questions.json").write_text("[]", encoding="utf-8")
    settings = _settings(
        tmp_path,
        {
            "explicit": {
                "repo": "repo",
                "questions": "questions.json",
                "out_dir": "custom-runs",
                "nodes": [
                    {"kind": "retrieve", "id": "ret", "top_k": 2},
                    {"kind": "purity", "id": "pur", "tokenizer": "whitespace"},
                ],
            }
        },
    )

    compiled = _compile_recipe(settings, "explicit", ("nodes.0.top_k=4",))

    assert compiled.workflow.nodes[0].top_k == 4
    assert compiled.repo == (tmp_path / "repo").resolve()
    assert compiled.questions == (tmp_path / "questions.json").resolve()
    assert compiled.out_dir == (tmp_path / "custom-runs").resolve()
