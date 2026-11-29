"""Typed contracts shared by workflow nodes, planning, and execution."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Annotated, Literal, Union

from pydantic import ConfigDict, Field, field_validator

from .models import BenchModel, Usage
from .provenance import CodeProvenance, InputProvenance
from .runners.retrieval import PreparedRetrieval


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


class NodeCapabilities(BenchModel):
    produces_ranked: bool = False
    requires_ranked: bool = False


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
