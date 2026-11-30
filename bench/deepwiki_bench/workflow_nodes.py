"""Serializable workflow nodes and their task-specific runner adapters."""

from __future__ import annotations

import json
import os
from typing import Annotated, Any, ClassVar, Literal, Union

from pydantic import Field, field_validator, model_validator

from . import cost, runio
from .models import BenchModel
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
from .runners.retrieval import RetrievalRunner
from .workflow_node_support import (
    require_run_input as _require_run_input,
    resolve_provider as _resolve_provider,
)
from .workflow_preparation import (
    average_chunk_tokens as _average_chunk_tokens,
    resolve_baseline as _resolve_baseline,
    retrieval_prepared as _retrieval_prepared,
    _prepared_for as _prepared_for,
    retrieval_spec as _retrieval_spec,
)
from .workflow_types import (
    ArtifactNodeOutput,
    NodeCapabilities,
    NodeOutput,
    NodePlan,
    RunContext,
    RunNodeOutput,
)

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
