"""Pydantic-node workflow kernel for composable benchmark runs.

Nodes are frozen Pydantic models. Each node owns its planning estimate and its
runtime execution; the graph only validates topology, capabilities, and
provenance. No runtime graph mutation, no hidden cache: a workflow run is a
lineage of child run directories.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal, Union

from pydantic import ConfigDict, Field, field_validator, model_validator

from . import cost, runio
from .config import RunSpec
from .models import BenchModel, Query, Usage
from .providers.live_transports import (
    LiveDecisionProvider,
    LiveGenerator,
    LiveReranker,
    ProviderAuthError,
    build_embedding_provider,
)
from .runners.decider import DeciderRunner
from .runners.generate import GenerateRunner
from .runners.purity import PurityRunner
from .runners.rerank import RerankRunner
from .runners.retrieval import PreparedRetrieval, RetrievalRunner


# ---------------------------------------------------------------------------
# planning and output contracts


class NodePlan(BenchModel):
    node_id: str
    kind: str
    provider: str | None = None
    model: str | None = None
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    upper_cost_usd: float = 0.0
    price_available: bool = True
    estimated_queries: int = 0
    estimated_top_k: int = 0
    avg_chunk_tokens: int = 0


class RunNodeOutput(BenchModel):
    kind: Literal["run"] = "run"
    node_id: str
    run_dir: Path
    parent_run_id: str | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    usage: Usage = Field(default_factory=Usage)


class ArtifactNodeOutput(BenchModel):
    kind: Literal["artifact"] = "artifact"
    node_id: str
    run_dir: Path
    artifacts: tuple[str, ...] = ()
    metrics: dict[str, float] = Field(default_factory=dict)
    usage: Usage = Field(default_factory=Usage)


NodeOutput = Annotated[
    Union[RunNodeOutput, ArtifactNodeOutput],
    Field(discriminator="kind"),
]


class NodeRunRecord(BenchModel):
    node_id: str
    kind: str
    status: Literal["succeeded", "failed"]
    run_dir: Path | None = None
    parent_run_id: str | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    usage: Usage = Field(default_factory=Usage)
    error: str | None = None


# ---------------------------------------------------------------------------
# node capabilities and graph


class NodeCapabilities(BenchModel):
    produces_ranked: bool = False
    requires_ranked: bool = False


class BaseStageNode(BenchModel):
    required_slots: ClassVar[tuple[str, ...]] = ()

    id: str
    version: int = 1

    @field_validator("id")
    @classmethod
    def id_must_not_be_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("node id must not be empty")
        return value

    def capabilities(self) -> NodeCapabilities:
        return NodeCapabilities()

    def build_provider(self) -> Any | None:
        return None

    def validate_runtime(self) -> None:
        return None

    def plan(self, ctx: "RunContext", upstream: dict[str, NodePlan]) -> NodePlan:
        raise NotImplementedError

    def execute(
        self, ctx: "RunContext", inputs: dict[str, NodeOutput]
    ) -> NodeOutput:
        raise NotImplementedError


class RetrieveNode(BaseStageNode):
    kind: Literal["retrieve"] = "retrieve"
    provider: str = "voyage-context"
    model: str = "voyage-context-4"
    dimensions: int | None = 1024
    chunker: Literal["cast", "word"] = "cast"
    budget: int = 1400
    word_budget: int = 350
    word_overlap: int = 100
    stride: int = 1
    max_files: int | None = None
    top_k: int = 10
    k_values: tuple[int, ...] = (1, 5, 10)
    extensions: tuple[str, ...] = (".rs",)
    exclude: tuple[str, ...] = ()
    baseline: str | None = None
    name: str | None = None
    report: bool = True

    @field_validator("k_values")
    @classmethod
    def validate_k_values(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not value or any(k < 1 for k in value):
            raise ValueError("k values must be positive")
        return tuple(sorted(set(value)))

    @model_validator(mode="after")
    def validate_ranges(self) -> "RetrieveNode":
        if self.top_k < 1:
            raise ValueError("top_k must be positive")
        if self.budget < 1 or self.word_budget < 1:
            raise ValueError("chunk budgets must be positive")
        if self.stride < 1:
            raise ValueError("stride must be positive")
        if self.max_files is not None and self.max_files < 1:
            raise ValueError("max_files must be positive")
        if self.word_overlap < 0 or self.word_overlap >= self.word_budget:
            raise ValueError("word_overlap must be in [0, word_budget)")
        return self

    def capabilities(self) -> NodeCapabilities:
        return NodeCapabilities(produces_ranked=True)

    def build_provider(self) -> Any:
        key_map = {
            "openai": "OPENAI_API_KEY",
            "voyage": "VOYAGE_API_KEY",
            "voyage-context": "VOYAGE_API_KEY",
        }
        env_name = key_map.get(self.provider)
        if env_name and not os.environ.get(env_name):
            raise ProviderAuthError(f"{env_name} is not set.")
        return build_embedding_provider(
            self.provider, self.model, dimensions=self.dimensions
        )

    def plan(self, ctx: "RunContext", upstream: dict[str, NodePlan]) -> NodePlan:
        spec, prepared = _retrieval_prepared(ctx, self)
        texts = [chunk.text for chunk in prepared.chunks] + [
            query.text for query in prepared.queries
        ]
        try:
            quote = cost.quote_texts(self.provider, self.model, texts)
            price_available = True
        except cost.UnknownModelError:
            quote = None
            price_available = False
        return NodePlan(
            node_id=self.id,
            kind=self.kind,
            provider=self.provider,
            model=self.model,
            requests=len(texts),
            input_tokens=sum(cost.estimate_tokens(text) for text in texts),
            estimated_cost_usd=quote.cost_usd if quote else 0.0,
            upper_cost_usd=quote.upper_usd if quote else 0.0,
            price_available=price_available,
            estimated_queries=len(prepared.queries),
            estimated_top_k=min(self.top_k, len(prepared.chunks)),
            avg_chunk_tokens=_average_chunk_tokens(prepared.chunks),
        )

    def execute(
        self, ctx: "RunContext", inputs: dict[str, NodeOutput]
    ) -> NodeOutput:
        client = _resolve_provider(ctx, self)
        if client is None:
            raise ValueError("retrieval requires an injected embedding provider")
        spec = _retrieval_spec(ctx, self)
        prepared = _prepared_for(ctx, spec)
        result = RetrievalRunner().run(spec, client, prepared=prepared)
        return RunNodeOutput(
            node_id=self.id,
            run_dir=result.run_dir,
            metrics=dict(result.metrics),
            usage=result.usage,
        )


class RerankNode(BaseStageNode):
    required_slots: ClassVar[tuple[str, ...]] = ("parent",)

    kind: Literal["rerank"] = "rerank"
    model: str = "rerank-3"
    top_k: int = 20
    baseline: str | None = None
    name: str | None = None

    @model_validator(mode="after")
    def validate_ranges(self) -> "RerankNode":
        if self.top_k < 1:
            raise ValueError("top_k must be positive")
        if not self.model:
            raise ValueError("model must not be empty")
        return self

    def capabilities(self) -> NodeCapabilities:
        return NodeCapabilities(produces_ranked=True, requires_ranked=True)

    def build_provider(self) -> Any:
        if not os.environ.get("VOYAGE_API_KEY"):
            raise ProviderAuthError("VOYAGE_API_KEY is not set.")
        return LiveReranker(model=self.model)

    def plan(self, ctx: "RunContext", upstream: dict[str, NodePlan]) -> NodePlan:
        parent = upstream["parent"]
        requests = parent.estimated_queries
        tokens = (
            parent.estimated_queries
            * parent.estimated_top_k
            * parent.avg_chunk_tokens
        )
        try:
            quote = cost.quote("voyage", self.model, requests=requests, input_tokens=tokens)
            price_available = True
        except cost.UnknownModelError:
            quote = None
            price_available = False
        return NodePlan(
            node_id=self.id,
            kind=self.kind,
            provider="voyage",
            model=self.model,
            requests=requests,
            input_tokens=tokens,
            estimated_cost_usd=quote.cost_usd if quote else 0.0,
            upper_cost_usd=quote.upper_usd if quote else 0.0,
            price_available=price_available,
            estimated_queries=parent.estimated_queries,
            estimated_top_k=min(self.top_k, parent.estimated_top_k),
            avg_chunk_tokens=parent.avg_chunk_tokens,
        )

    def execute(
        self, ctx: "RunContext", inputs: dict[str, NodeOutput]
    ) -> NodeOutput:
        parent = _require_run_input(self.id, inputs, slot="parent")
        client = _resolve_provider(ctx, self)
        if client is None:
            raise ValueError("rerank requires an injected reranker")
        result = RerankRunner().run(
            parent.run_dir,
            out_dir=ctx.out_dir,
            model=self.model,
            top_k=self.top_k,
            name=self.name,
            reranker=client,
            baseline=_resolve_baseline(ctx, self.baseline),
        )
        return RunNodeOutput(
            node_id=self.id,
            run_dir=result.child_dir,
            parent_run_id=result.manifest.get("parent_run_id"),
            metrics=dict(result.metrics),
            usage=result.usage,
        )


class PurityNode(BaseStageNode):
    required_slots: ClassVar[tuple[str, ...]] = ("parent",)

    kind: Literal["purity"] = "purity"
    k_values: tuple[int, ...] = (1, 5, 10)
    tokenizer: Literal["tiktoken", "whitespace"] = "tiktoken"
    baseline: str | None = None
    name: str | None = None

    @field_validator("k_values")
    @classmethod
    def validate_k_values(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not value or any(k < 1 for k in value):
            raise ValueError("k values must be positive")
        return tuple(sorted(set(value)))

    def capabilities(self) -> NodeCapabilities:
        return NodeCapabilities(produces_ranked=True, requires_ranked=True)

    def plan(self, ctx: "RunContext", upstream: dict[str, NodePlan]) -> NodePlan:
        parent = upstream["parent"]
        return NodePlan(
            node_id=self.id,
            kind=self.kind,
            requests=0,
            input_tokens=0,
            estimated_cost_usd=0.0,
            upper_cost_usd=0.0,
            price_available=True,
            estimated_queries=parent.estimated_queries,
            estimated_top_k=parent.estimated_top_k,
            avg_chunk_tokens=parent.avg_chunk_tokens,
        )

    def execute(
        self, ctx: "RunContext", inputs: dict[str, NodeOutput]
    ) -> NodeOutput:
        parent = _require_run_input(self.id, inputs, slot="parent")
        result = PurityRunner().run(
            parent.run_dir,
            out_dir=ctx.out_dir,
            k_values=self.k_values,
            tokenizer=self.tokenizer,
            name=self.name,
            baseline=_resolve_baseline(ctx, self.baseline),
        )
        return RunNodeOutput(
            node_id=self.id,
            run_dir=result.child_dir,
            parent_run_id=result.manifest.get("parent_run_id"),
            metrics=dict(result.metrics),
            usage=result.usage,
        )


class GenerateNode(BaseStageNode):
    required_slots: ClassVar[tuple[str, ...]] = ("parent",)

    kind: Literal["generate"] = "generate"
    model: str = "gpt-5.4-mini"
    modules: int = 10
    baseline: str | None = None
    name: str | None = None

    @model_validator(mode="after")
    def validate_modules(self) -> "GenerateNode":
        if self.modules < 1:
            raise ValueError("modules must be positive")
        return self

    def capabilities(self) -> NodeCapabilities:
        return NodeCapabilities(requires_ranked=True)

    def build_provider(self) -> Any:
        if not os.environ.get("OPENAI_API_KEY"):
            raise ProviderAuthError("OPENAI_API_KEY is not set.")
        return LiveGenerator(model=self.model)

    def plan(self, ctx: "RunContext", upstream: dict[str, NodePlan]) -> NodePlan:
        parent = upstream["parent"]
        requests = min(self.modules, parent.estimated_queries)
        input_tokens = requests * (
            parent.estimated_top_k * parent.avg_chunk_tokens + 200
        )
        output_tokens = requests * 300
        try:
            quote = cost.quote(
                "openai",
                self.model,
                requests=requests,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
            price_available = True
        except cost.UnknownModelError:
            quote = None
            price_available = False
        return NodePlan(
            node_id=self.id,
            kind=self.kind,
            provider="openai",
            model=self.model,
            requests=requests,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=quote.cost_usd if quote else 0.0,
            upper_cost_usd=quote.upper_usd if quote else 0.0,
            price_available=price_available,
            estimated_queries=parent.estimated_queries,
            estimated_top_k=0,
            avg_chunk_tokens=0,
        )

    def execute(
        self, ctx: "RunContext", inputs: dict[str, NodeOutput]
    ) -> NodeOutput:
        parent = _require_run_input(self.id, inputs, slot="parent")
        client = _resolve_provider(ctx, self)
        if client is None:
            raise ValueError("generate requires an injected generator")
        result = GenerateRunner().run(
            parent.run_dir,
            out_dir=ctx.out_dir,
            generator=client,
            modules=self.modules,
            name=self.name,
            baseline=_resolve_baseline(ctx, self.baseline),
        )
        return RunNodeOutput(
            node_id=self.id,
            run_dir=result.child_dir,
            parent_run_id=result.manifest.get("parent_run_id"),
            metrics=dict(result.metrics),
            usage=result.usage,
        )


class DeciderNode(BaseStageNode):
    required_slots: ClassVar[tuple[str, ...]] = ("parent",)

    kind: Literal["decider"] = "decider"
    provider: Literal["perplexity", "local"] = "perplexity"
    model: str = "pplx-decider-v1.3"
    mode: Literal["pointwise", "packed"] = "pointwise"
    top_k: int = 100
    pack_size: int = 25
    min_score: float | None = None
    k_values: tuple[int, ...] = (1, 5, 10)
    prompt_template: str | None = None
    base_url: str | None = None
    baseline: str | None = None
    name: str | None = None

    @field_validator("k_values")
    @classmethod
    def validate_k_values(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not value or any(k < 1 for k in value):
            raise ValueError("k values must be positive")
        return tuple(sorted(set(value)))

    @model_validator(mode="after")
    def validate_ranges(self) -> "DeciderNode":
        if self.top_k < 1:
            raise ValueError("top_k must be positive")
        if self.pack_size < 1:
            raise ValueError("pack_size must be positive")
        if self.min_score is not None and not (0.0 <= self.min_score <= 1.0):
            raise ValueError("min_score must be in [0.0, 1.0]")
        return self

    def capabilities(self) -> NodeCapabilities:
        return NodeCapabilities(produces_ranked=True, requires_ranked=True)

    def build_provider(self) -> Any:
        client = LiveDecisionProvider(
            provider=self.provider,
            model=self.model,
            base_url=self.base_url,
        )
        client.validate_auth()
        return client

    def plan(self, ctx: "RunContext", upstream: dict[str, NodePlan]) -> NodePlan:
        parent = upstream["parent"]
        q_count = parent.estimated_queries
        cand_k = min(self.top_k, parent.estimated_top_k or self.top_k)
        avg_chunk_tok = parent.avg_chunk_tokens or 250
        if self.mode == "pointwise":
            requests = q_count * cand_k
            input_tokens = requests * (avg_chunk_tok + 25)
        else:
            packs_per_q = (cand_k + self.pack_size - 1) // self.pack_size
            requests = q_count * packs_per_q
            input_tokens = q_count * cand_k * (avg_chunk_tok + 12)
        try:
            quote = cost.quote(
                self.provider, self.model, requests=requests, input_tokens=input_tokens
            )
            return NodePlan(
                node_id=self.id,
                kind=self.kind,
                provider=self.provider,
                model=self.model,
                requests=quote.requests,
                input_tokens=quote.input_tokens,
                estimated_cost_usd=quote.cost_usd,
                upper_cost_usd=quote.upper_usd,
                price_available=True,
                estimated_queries=q_count,
                estimated_top_k=cand_k,
                avg_chunk_tokens=avg_chunk_tok,
            )
        except cost.UnknownModelError:
            return NodePlan(
                node_id=self.id,
                kind=self.kind,
                provider=self.provider,
                model=self.model,
                requests=requests,
                input_tokens=input_tokens,
                estimated_cost_usd=0.0,
                upper_cost_usd=0.0,
                price_available=False,
                estimated_queries=q_count,
                estimated_top_k=cand_k,
                avg_chunk_tokens=avg_chunk_tok,
            )

    def execute(
        self, ctx: "RunContext", inputs: dict[str, NodeOutput]
    ) -> NodeOutput:
        parent = _require_run_input(self.id, inputs, slot="parent")
        client = _resolve_provider(ctx, self)
        if client is None:
            raise ValueError("decider requires an injected DecisionProvider")
        result = DeciderRunner().run(
            parent.run_dir,
            out_dir=ctx.out_dir,
            provider=self.provider,
            model=self.model,
            mode=self.mode,
            top_k=self.top_k,
            pack_size=self.pack_size,
            min_score=self.min_score,
            k_values=self.k_values,
            prompt_template=self.prompt_template,
            base_url=self.base_url,
            decider=client,
            name=self.name or self.id,
            baseline=_resolve_baseline(ctx, self.baseline),
        )
        return RunNodeOutput(
            node_id=self.id,
            run_dir=result.child_dir,
            parent_run_id=result.manifest.get("parent_run_id"),
            metrics=dict(result.metrics),
            usage=result.usage,
        )


class FunctionNode(BaseStageNode):
    """Synchronous serializable callable node resolved via 'module.path:func_name'."""

    kind: Literal["function"] = "function"
    callable_ref: str
    params: dict[str, Any] = Field(default_factory=dict)
    emits_ranked: bool = False
    needs_ranked: bool = False
    name: str | None = None

    @model_validator(mode="after")
    def validate_callable_and_params(self) -> "FunctionNode":
        if ":" not in self.callable_ref:
            raise ValueError(
                f"invalid callable_ref '{self.callable_ref}'; expected"
                " 'module.path:func_name'"
            )
        module, attribute = self.callable_ref.split(":", 1)
        if not module or not attribute:
            raise ValueError(
                f"invalid callable_ref '{self.callable_ref}'; module and function"
                " must be non-empty"
            )
        try:
            json.dumps(self.params, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"FunctionNode '{self.id}' params must be strictly"
                f" JSON-serializable: {exc}"
            ) from exc
        return self

    def capabilities(self) -> NodeCapabilities:
        return NodeCapabilities(
            produces_ranked=self.emits_ranked,
            requires_ranked=self.needs_ranked,
        )

    def plan(self, ctx: "RunContext", upstream: dict[str, NodePlan]) -> NodePlan:
        parent = upstream.get("parent")
        if self.emits_ranked and parent is not None:
            return NodePlan(
                node_id=self.id,
                kind=self.kind,
                estimated_queries=parent.estimated_queries,
                estimated_top_k=parent.estimated_top_k,
                avg_chunk_tokens=parent.avg_chunk_tokens,
            )
        return NodePlan(node_id=self.id, kind=self.kind)

    def execute(
        self, ctx: "RunContext", inputs: dict[str, NodeOutput]
    ) -> NodeOutput:
        from importlib import import_module

        module_name, attribute = self.callable_ref.split(":", 1)
        function = getattr(import_module(module_name), attribute)
        parent = inputs.get("parent")
        parent_dir = parent.run_dir if parent is not None else None
        out_dir = runio.create_run_dir(
            ctx.out_dir,
            recipe="function",
            repository=ctx.repo,
            name=self.name or self.id,
        )
        parent_run_id: str | None = None
        if parent is not None:
            parent_run_id = getattr(parent, "parent_run_id", None) or parent.run_dir.name
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "run_id": out_dir.name,
            "recipe": "function",
            "created_at": runio.datetime.now(runio.timezone.utc).isoformat(),
            "status": "running",
            "parent_run_id": parent_run_id,
            "repo": {"path": str(ctx.repo)},
            "artifacts": [],
            "errors": [],
        }
        runio.write_json(out_dir / "manifest.json", manifest)
        try:
            result = function(
                context=ctx,
                params=dict(self.params),
                parent_run_dir=parent_dir,
                out_dir=out_dir,
            )
            payload = json.loads(json.dumps(result, default=str))
            runio.write_json(out_dir / "result.json", {"result": payload})
            manifest.update(
                {
                    "status": "succeeded",
                    "artifacts": [
                        runio.artifact_ref(out_dir, out_dir / "result.json")
                    ],
                }
            )
            runio.write_json(out_dir / "manifest.json", manifest)
            return ArtifactNodeOutput(
                node_id=self.id,
                run_dir=out_dir,
                artifacts=tuple(
                    artifact["path"] for artifact in manifest["artifacts"]
                ),
            )
        except Exception as exc:
            manifest.update(
                {
                    "status": "failed",
                    "errors": [
                        {
                            "code": (
                                "validation_error"
                                if isinstance(exc, ValueError)
                                else "provider_error"
                            ),
                            "message": str(exc),
                            "hint": "",
                        }
                    ],
                }
            )
            runio.write_json(out_dir / "manifest.json", manifest)
            raise


WorkflowNode = Annotated[
    Union[
        RetrieveNode,
        RerankNode,
        PurityNode,
        GenerateNode,
        DeciderNode,
        FunctionNode,
    ],
    Field(discriminator="kind"),
]


class WorkflowEdge(BenchModel):
    src: str
    dst: str
    slot: str = "parent"

    @field_validator("src", "dst", "slot")
    @classmethod
    def must_not_be_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("edge fields must not be empty")
        return value


# ---------------------------------------------------------------------------
# provenance


class CodeProvenance(BenchModel):
    package_version: str
    python_version: str
    bench_revision: str | None = None
    bench_dirty: bool | None = None
    bench_worktree_digest: str | None = None
    dependency_digest: str | None = None
    code_digest: str


class InputProvenance(BenchModel):
    repo_path: str
    repo_revision: str | None = None
    repo_dirty: bool | None = None
    repo_worktree_digest: str | None = None
    repo_lock_digest: str | None = None
    questions_digest: str | None = None
    input_digest: str


class RunContext(BenchModel):
    model_config = ConfigDict(
        frozen=False, extra="forbid", arbitrary_types_allowed=True
    )

    repo: Path
    questions: Path | None = None
    out_dir: Path = Path("runs")
    providers: dict[str, Any] = Field(default_factory=dict, exclude=True)
    prepared_cache: dict[str, PreparedRetrieval] = Field(
        default_factory=dict, exclude=True
    )
    code_provenance: CodeProvenance | None = Field(default=None, exclude=True)
    input_provenance: InputProvenance | None = Field(default=None, exclude=True)


class WorkflowPlan(BenchModel):
    workflow: str
    graph_digest: str
    code_digest: str
    input_digest: str
    code_provenance: CodeProvenance
    input_provenance: InputProvenance
    order: tuple[str, ...]
    nodes: tuple[NodePlan, ...]
    total_requests: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    total_upper_usd: float
    has_unpriced: bool


class WorkflowRun(BenchModel):
    workflow: str
    run_id: str
    run_dir: Path
    status: Literal["succeeded", "failed"]
    graph_digest: str
    code_digest: str
    input_digest: str
    code_provenance: CodeProvenance
    input_provenance: InputProvenance
    node_runs: tuple[NodeRunRecord, ...]
    outputs: dict[str, NodeOutput]
    total_usage: Usage
    errors: tuple[dict[str, str], ...] = ()
    started_at: str
    finished_at: str | None = None


class WorkflowRunError(RuntimeError):
    """Raised when a workflow node fails during execution."""

    def __init__(self, node_id: str, cause: BaseException) -> None:
        super().__init__(f"node '{node_id}' failed: {cause}")
        self.node_id = node_id


# ---------------------------------------------------------------------------
# graph model


class BenchWorkflow(BenchModel):
    name: str
    nodes: tuple[WorkflowNode, ...]
    edges: tuple[WorkflowEdge, ...] = ()

    @model_validator(mode="after")
    def validate_graph(self) -> "BenchWorkflow":
        if not self.name:
            raise ValueError("workflow name must not be empty")
        if not self.nodes:
            raise ValueError("workflow must contain at least one node")

        by_id: dict[str, BaseStageNode] = {}
        for node in self.nodes:
            if node.id in by_id:
                raise ValueError(f"duplicate node id: {node.id}")
            by_id[node.id] = node

        effective = self.effective_edges()
        for edge in effective:
            if edge.src not in by_id:
                raise ValueError(f"edge source not found: {edge.src}")
            if edge.dst not in by_id:
                raise ValueError(f"edge destination not found: {edge.dst}")
            if edge.src == edge.dst:
                raise ValueError(f"node '{edge.src}' cannot depend on itself")

        incoming: dict[str, dict[str, str]] = {node.id: {} for node in self.nodes}
        for edge in effective:
            slots = incoming[edge.dst]
            if edge.slot in slots:
                raise ValueError(
                    f"node '{edge.dst}' has multiple inputs for slot"
                    f" '{edge.slot}'"
                )
            slots[edge.slot] = edge.src

        for node in self.nodes:
            missing = set(node.required_slots) - set(incoming[node.id])
            if missing:
                raise ValueError(
                    f"node '{node.id}' ({node.kind}) missing required input"
                    f" slot(s): {', '.join(sorted(missing))}"
                )
            if node.capabilities().requires_ranked and "parent" not in incoming[node.id]:
                raise ValueError(
                    f"{node.kind} '{node.id}' requires a ranked 'parent' input"
                )

        for edge in effective:
            if edge.slot != "parent":
                continue
            src = by_id[edge.src]
            dst = by_id[edge.dst]
            if dst.capabilities().requires_ranked and not src.capabilities().produces_ranked:
                raise ValueError(
                    f"{dst.kind} '{dst.id}' requires ranked input; got"
                    f" {src.kind} '{src.id}'"
                )

        self.topological_order()
        return self

    def effective_edges(self) -> tuple[WorkflowEdge, ...]:
        if self.edges:
            return self.edges
        return tuple(
            WorkflowEdge(src=left.id, dst=right.id, slot="parent")
            for left, right in zip(self.nodes, self.nodes[1:])
        )

    def _incoming_slots(self) -> dict[str, dict[str, str]]:
        incoming: dict[str, dict[str, str]] = {node.id: {} for node in self.nodes}
        for edge in self.effective_edges():
            incoming[edge.dst][edge.slot] = edge.src
        return incoming

    def terminal_node_ids(self) -> tuple[str, ...]:
        sources = {edge.src for edge in self.effective_edges()}
        return tuple(node.id for node in self.nodes if node.id not in sources)

    def topological_order(self) -> tuple[str, ...]:
        incoming_count: dict[str, int] = {node.id: 0 for node in self.nodes}
        outgoing: dict[str, list[str]] = {node.id: [] for node in self.nodes}
        for edge in self.effective_edges():
            incoming_count[edge.dst] += 1
            outgoing[edge.src].append(edge.dst)
        queue = [node.id for node in self.nodes if incoming_count[node.id] == 0]
        order: list[str] = []
        while queue:
            current = queue.pop(0)
            order.append(current)
            for destination in outgoing[current]:
                incoming_count[destination] -= 1
                if incoming_count[destination] == 0:
                    queue.append(destination)
        if len(order) != len(self.nodes):
            raise ValueError("workflow graph contains a cycle")
        return tuple(order)

    def graph_digest(self) -> str:
        payload = {
            "name": self.name,
            "nodes": [node.model_dump(mode="json") for node in self.nodes],
            "edges": [edge.model_dump(mode="json") for edge in self.effective_edges()],
        }
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def plan(self, ctx: RunContext) -> WorkflowPlan:
        code_prov, input_prov = _ensure_provenance(ctx)
        order = self.topological_order()
        by_id = {node.id: node for node in self.nodes}
        incoming = self._incoming_slots()
        plans_by_node: dict[str, NodePlan] = {}
        node_plans: list[NodePlan] = []
        for node_id in order:
            node = by_id[node_id]
            upstream = {
                slot: plans_by_node[src]
                for slot, src in incoming[node_id].items()
            }
            node_plan = node.plan(ctx, upstream)
            if node_plan.node_id != node.id:
                raise ValueError(
                    f"node plan id mismatch: expected '{node.id}', got"
                    f" '{node_plan.node_id}'"
                )
            plans_by_node[node.id] = node_plan
            node_plans.append(node_plan)
        return WorkflowPlan(
            workflow=self.name,
            graph_digest=self.graph_digest(),
            code_digest=code_prov.code_digest,
            input_digest=input_prov.input_digest,
            code_provenance=code_prov,
            input_provenance=input_prov,
            order=order,
            nodes=tuple(node_plans),
            total_requests=sum(plan.requests for plan in node_plans),
            total_input_tokens=sum(plan.input_tokens for plan in node_plans),
            total_output_tokens=sum(plan.output_tokens for plan in node_plans),
            total_cost_usd=sum(plan.estimated_cost_usd for plan in node_plans),
            total_upper_usd=sum(plan.upper_cost_usd for plan in node_plans),
            has_unpriced=any(not plan.price_available for plan in node_plans),
        )

    def run(
        self,
        ctx: RunContext,
        *,
        plan: WorkflowPlan | None = None,
        name: str | None = None,
    ) -> WorkflowRun:
        code_prov, input_prov = _ensure_provenance(ctx)
        plan = plan or self.plan(ctx)
        if plan.graph_digest != self.graph_digest():
            raise ValueError("workflow plan does not match this workflow graph")

        order = plan.order
        by_id = {node.id: node for node in self.nodes}
        incoming = self._incoming_slots()

        for node_id in order:
            _resolve_provider(ctx, by_id[node_id])

        workflow_dir = runio.create_run_dir(
            ctx.out_dir,
            recipe=self.name,
            repository=ctx.repo,
            name=name,
        )
        started_at = runio.datetime.now(runio.timezone.utc).isoformat()
        runio.write_json(
            workflow_dir / "manifest.json",
            {
                "schema_version": 1,
                "run_id": workflow_dir.name,
                "recipe": self.name,
                "created_at": started_at,
                "status": "running",
                "parent_run_id": None,
                "workflow": self.name,
                "graph_digest": plan.graph_digest,
                "code_digest": code_prov.code_digest,
                "input_digest": input_prov.input_digest,
                "node_runs": [],
                "outputs": {},
                "total_usage": Usage().model_dump(mode="json"),
                "errors": [],
            },
        )
        outputs: dict[str, NodeOutput] = {}
        records: list[NodeRunRecord] = []
        total_usage = Usage()
        current_id: str | None = None
        try:
            for node_id in order:
                current_id = node_id
                node = by_id[node_id]
                inputs = {
                    slot: outputs[src]
                    for slot, src in incoming[node_id].items()
                }
                result = node.execute(ctx, inputs)
                outputs[node_id] = result
                records.append(
                    NodeRunRecord(
                        node_id=node.id,
                        kind=node.kind,
                        status="succeeded",
                        run_dir=result.run_dir,
                        parent_run_id=getattr(result, "parent_run_id", None),
                        metrics=dict(result.metrics),
                        usage=result.usage,
                    )
                )
                total_usage = _add_usage(total_usage, result.usage)

            run = WorkflowRun(
                workflow=self.name,
                run_id=workflow_dir.name,
                run_dir=workflow_dir,
                status="succeeded",
                graph_digest=plan.graph_digest,
                code_digest=code_prov.code_digest,
                input_digest=input_prov.input_digest,
                code_provenance=code_prov,
                input_provenance=input_prov,
                node_runs=tuple(records),
                outputs=outputs,
                total_usage=total_usage,
                started_at=started_at,
                finished_at=runio.datetime.now(runio.timezone.utc).isoformat(),
            )
            _write_run_manifest(run, self.name)
            return run
        except Exception as exc:
            failed_usage = (
                _usage_from_provider(ctx, by_id[current_id])
                if current_id is not None
                else Usage()
            )
            total_usage = _add_usage(total_usage, failed_usage)
            if current_id is not None:
                records.append(
                    NodeRunRecord(
                        node_id=current_id,
                        kind=by_id[current_id].kind,
                        status="failed",
                        usage=failed_usage,
                        error=str(exc),
                    )
                )
            run = WorkflowRun(
                workflow=self.name,
                run_id=workflow_dir.name,
                run_dir=workflow_dir,
                status="failed",
                graph_digest=plan.graph_digest,
                code_digest=code_prov.code_digest,
                input_digest=input_prov.input_digest,
                code_provenance=code_prov,
                input_provenance=input_prov,
                node_runs=tuple(records),
                outputs=outputs,
                total_usage=total_usage,
                errors=(
                    {
                        "code": (
                            "validation_error"
                            if isinstance(exc, ValueError)
                            else "provider_error"
                        ),
                        "message": str(exc),
                        "hint": "",
                    },
                ),
                started_at=started_at,
                finished_at=runio.datetime.now(runio.timezone.utc).isoformat(),
            )
            _write_run_manifest(run, self.name)
            raise WorkflowRunError(current_id or "unknown", exc) from exc


def _write_run_manifest(run: WorkflowRun, recipe: str) -> None:
    payload = run.model_dump(mode="json")
    payload["recipe"] = recipe
    payload["parent_run_id"] = None
    runio.write_json(run.run_dir / "manifest.json", payload)


def _add_usage(left: Usage, right: Usage) -> Usage:
    return Usage(
        requests=left.requests + right.requests,
        input_tokens=left.input_tokens + right.input_tokens,
        output_tokens=left.output_tokens + right.output_tokens,
        cost_usd=left.cost_usd + right.cost_usd,
    )


def _resolve_provider(ctx: RunContext, node: BaseStageNode) -> Any | None:
    """Lookup injected provider by ``node.id``, then single-provider ``node.kind``
    fallback, else build and cache it.
    """
    if node.id in ctx.providers and ctx.providers[node.id] is not None:
        return ctx.providers[node.id]
    kind = getattr(node, "kind", None)
    if (
        isinstance(kind, str)
        and kind in ctx.providers
        and ctx.providers[kind] is not None
    ):
        ctx.providers[node.id] = ctx.providers[kind]
        return ctx.providers[node.id]
    built = node.build_provider()
    if built is not None:
        ctx.providers[node.id] = built
    return built


def _require_run_input(
    node_id: str, inputs: dict[str, NodeOutput], *, slot: str
) -> NodeOutput:
    value = inputs.get(slot)
    if value is None:
        raise ValueError(f"node '{node_id}' is missing input slot '{slot}'")
    return value


def _usage_from_provider(ctx: RunContext, node: BaseStageNode) -> Usage:
    provider = None
    if node.id in ctx.providers and ctx.providers[node.id] is not None:
        provider = ctx.providers[node.id]
    elif node.kind in ctx.providers and ctx.providers[node.kind] is not None:
        provider = ctx.providers[node.kind]
    if provider is None:
        return Usage()
    requests = max(0, int(getattr(provider, "requests", 0) or 0))
    input_tokens = max(0, int(getattr(provider, "input_tokens", 0) or 0))
    output_tokens = max(0, int(getattr(provider, "output_tokens", 0) or 0))
    provider_name, model = _node_provider_model(node)
    cost_usd = 0.0
    if provider_name and model:
        try:
            price = cost.get_price(provider_name, model)
        except cost.UnknownModelError:
            price = None
        if price is not None:
            cost_usd = (
                requests * price.per_request
                + input_tokens / 1_000_000 * price.input_per_million
                + output_tokens / 1_000_000 * price.output_per_million
            )
    return Usage(
        requests=requests,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )


def _node_provider_model(node: BaseStageNode) -> tuple[str | None, str | None]:
    if isinstance(node, RetrieveNode):
        return node.provider, node.model
    if isinstance(node, RerankNode):
        return "voyage", node.model
    if isinstance(node, GenerateNode):
        return "openai", node.model
    if isinstance(node, DeciderNode):
        return node.provider, node.model
    return None, None


def _retrieval_spec(ctx: RunContext, node: RetrieveNode) -> RunSpec:
    if ctx.questions is None:
        raise ValueError(f"retrieval node '{node.id}' requires a questions file")
    questions = Path(ctx.questions)
    if not questions.is_file():
        raise ValueError(f"questions file not found: {questions}")
    return RunSpec(
        repository=ctx.repo,
        evaluator="retrieval",
        questions=questions,
        provider=node.provider,
        model=node.model,
        chunker=node.chunker,
        budget=node.budget,
        word_budget=node.word_budget,
        word_overlap=node.word_overlap,
        top_k=node.top_k,
        k_values=node.k_values,
        stride=node.stride,
        out_dir=ctx.out_dir,
        name=node.name,
        report=node.report,
        baseline=_resolve_baseline(ctx, node.baseline),
        parameters={
            "dimensions": node.dimensions,
            "extensions": list(node.extensions),
            "exclude": list(node.exclude),
            "max_files": node.max_files,
        },
    )


def _prepared_key(ctx: RunContext, spec: RunSpec) -> str:
    questions_digest = ""
    if spec.questions is not None and Path(spec.questions).is_file():
        questions_digest = hashlib.sha256(
            Path(spec.questions).read_bytes()
        ).hexdigest()
    input_provenance = ctx.input_provenance or capture_input_provenance(ctx)
    payload = {
        "identity": spec.identity_payload(),
        "repository": str(spec.repository),
        "questions_digest": questions_digest,
        "repo_revision": input_provenance.repo_revision,
        "repo_worktree_digest": input_provenance.repo_worktree_digest,
        "repo_lock_digest": input_provenance.repo_lock_digest,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _prepared_for(ctx: RunContext, spec: RunSpec) -> PreparedRetrieval:
    key = _prepared_key(ctx, spec)
    cached = ctx.prepared_cache.get(key)
    if cached is None:
        cached = RetrievalRunner().prepare(spec)
        ctx.prepared_cache[key] = cached
    return cached


def _retrieval_prepared(
    ctx: RunContext, node: RetrieveNode
) -> tuple[RunSpec, PreparedRetrieval]:
    spec = _retrieval_spec(ctx, node)
    return spec, _prepared_for(ctx, spec)


def _average_chunk_tokens(chunks: Sequence[Any]) -> int:
    if not chunks:
        return 0
    total = sum(cost.estimate_tokens(chunk.text) for chunk in chunks)
    return max(1, round(total / len(chunks)))


def _resolve_baseline(ctx: RunContext, value: str | None) -> Path | None:
    if not value:
        return None
    raw = Path(value).expanduser()
    if raw.is_absolute():
        if raw.exists():
            return raw
        raise ValueError(f"baseline not found: {raw}")
    candidates = [raw, Path(ctx.out_dir) / raw, Path(ctx.repo) / raw]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise ValueError(f"baseline not found: {value}")


# ---------------------------------------------------------------------------
# provenance capture


def _git_worktree_snapshot(
    directory: Path, *, exclude_dir: Path | None = None
) -> tuple[str | None, bool | None, str | None]:
    root = Path(directory).resolve()
    pathspec: list[str] = ["--", "."]
    if exclude_dir is not None:
        try:
            relative = Path(exclude_dir).resolve().relative_to(root).as_posix()
        except ValueError:
            relative = ""
        if relative and relative != ".":
            pathspec.extend(
                [f":(exclude){relative}", f":(exclude){relative}/**"]
            )
    try:
        revision = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        head = revision.stdout.strip() or None
        if head is None:
            return None, None, None
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", *pathspec],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if status.returncode != 0:
            return head, None, None
        dirty = bool(status.stdout.strip())
        if not dirty:
            return head, False, "clean"
        diff = subprocess.run(
            ["git", "-C", str(root), "diff", "--binary", "HEAD", *pathspec],
            capture_output=True,
            check=False,
            timeout=10,
        )
        if diff.returncode != 0:
            return head, True, None
        untracked = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "--others",
                "--exclude-standard",
                *pathspec,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if untracked.returncode != 0:
            return head, True, None
        hasher = hashlib.sha256()
        hasher.update(diff.stdout)
        for line in sorted(
            entry.strip() for entry in untracked.stdout.splitlines() if entry.strip()
        ):
            path = root / line
            if path.is_file():
                hasher.update(line.encode("utf-8"))
                hasher.update(hashlib.sha256(path.read_bytes()).digest())
        return head, True, hasher.hexdigest()
    except (OSError, subprocess.SubprocessError):
        return None, None, None


def capture_code_provenance() -> CodeProvenance:
    package_version = _package_version()
    python_version = platform.python_version()
    bench_root = Path(__file__).resolve().parents[1]
    head, dirty, worktree = _git_worktree_snapshot(bench_root)

    dependency_hasher = hashlib.sha256()
    dependency_found = False
    for path in (bench_root / "uv.lock", bench_root / "pyproject.toml"):
        if path.is_file():
            dependency_hasher.update(path.name.encode("utf-8"))
            dependency_hasher.update(path.read_bytes())
            dependency_found = True
    dependency_digest = dependency_hasher.hexdigest() if dependency_found else None

    payload = {
        "package_version": package_version,
        "python_version": python_version,
        "bench_revision": head,
        "bench_dirty": dirty,
        "bench_worktree_digest": worktree,
        "dependency_digest": dependency_digest,
    }
    code_digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return CodeProvenance(
        package_version=package_version,
        python_version=python_version,
        bench_revision=head,
        bench_dirty=dirty,
        bench_worktree_digest=worktree,
        dependency_digest=dependency_digest,
        code_digest=code_digest,
    )


def capture_input_provenance(ctx: RunContext) -> InputProvenance:
    repo_root = Path(ctx.repo).resolve()
    head, dirty, worktree = _git_worktree_snapshot(
        repo_root, exclude_dir=Path(ctx.out_dir)
    )
    lock_path = repo_root / "uv.lock"
    lock_digest = (
        hashlib.sha256(lock_path.read_bytes()).hexdigest()
        if lock_path.is_file()
        else None
    )
    questions_digest = None
    if ctx.questions is not None and Path(ctx.questions).is_file():
        questions_digest = hashlib.sha256(
            Path(ctx.questions).read_bytes()
        ).hexdigest()
    payload = {
        "repo_revision": head,
        "repo_dirty": dirty,
        "repo_worktree_digest": worktree,
        "repo_lock_digest": lock_digest,
        "questions_digest": questions_digest,
    }
    input_digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return InputProvenance(
        repo_path=str(repo_root),
        repo_revision=head,
        repo_dirty=dirty,
        repo_worktree_digest=worktree,
        repo_lock_digest=lock_digest,
        questions_digest=questions_digest,
        input_digest=input_digest,
    )


def _ensure_provenance(
    ctx: RunContext,
) -> tuple[CodeProvenance, InputProvenance]:
    if ctx.code_provenance is None:
        ctx.code_provenance = capture_code_provenance()
    if ctx.input_provenance is None:
        ctx.input_provenance = capture_input_provenance(ctx)
    return ctx.code_provenance, ctx.input_provenance


def _package_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("deepwiki-bench")
    except PackageNotFoundError:
        return "0.1.0"


__all__ = [
    "ArtifactNodeOutput",
    "BaseStageNode",
    "BenchWorkflow",
    "CodeProvenance",
    "DeciderNode",
    "FunctionNode",
    "GenerateNode",
    "InputProvenance",
    "NodeCapabilities",
    "NodeOutput",
    "NodePlan",
    "NodeRunRecord",
    "PurityNode",
    "RerankNode",
    "RetrieveNode",
    "RunContext",
    "RunNodeOutput",
    "WorkflowEdge",
    "WorkflowPlan",
    "WorkflowRun",
    "WorkflowRunError",
    "capture_code_provenance",
    "capture_input_provenance",
]
