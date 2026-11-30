"""Pydantic-node workflow kernel for composable benchmark runs.

Nodes are frozen Pydantic models. Each node owns its planning estimate and its
runtime execution; the graph only validates topology, capabilities, and
provenance. No runtime graph mutation, no hidden cache: a workflow run is a
lineage of child run directories.
"""

from __future__ import annotations

from pydantic import model_validator

from .models import BenchModel

from .provenance import (
    CodeProvenance,
    InputProvenance,
    capture_code_provenance,
    capture_input_provenance,
)
from .workflow_types import (
    ArtifactNodeOutput,
    NodeCapabilities,
    NodeOutput,
    NodePlan,
    NodeRunRecord,
    RunContext,
    RunNodeOutput,
    WorkflowEdge,
    WorkflowPlan,
    WorkflowRun,
    WorkflowRunError,
)
from .workflow_nodes import (
    BaseStageNode,
    DeciderNode,
    FunctionNode,
    GenerateNode,
    PurityNode,
    RerankNode,
    RetrieveNode,
    WorkflowNode,
)
from .workflow_graph import (
    effective_edges as graph_effective_edges,
    graph_digest,
    incoming_slots,
    terminal_node_ids,
    topological_order as graph_topological_order,
    validate_graph,
)
from .workflow_execution import execute_workflow


# ---------------------------------------------------------------------------
# graph model


class BenchWorkflow(BenchModel):
    name: str
    nodes: tuple[WorkflowNode, ...]
    edges: tuple[WorkflowEdge, ...] = ()

    @model_validator(mode="after")
    def validate_graph(self) -> "BenchWorkflow":
        return validate_graph(self)

    def effective_edges(self) -> tuple[WorkflowEdge, ...]:
        return graph_effective_edges(self)

    def _incoming_slots(self) -> dict[str, dict[str, str]]:
        return incoming_slots(self)

    def terminal_node_ids(self) -> tuple[str, ...]:
        return terminal_node_ids(self)

    def topological_order(self) -> tuple[str, ...]:
        return graph_topological_order(self)

    def graph_digest(self) -> str:
        return graph_digest(self)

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
        return execute_workflow(
            self, ctx, plan, name, code_prov, input_prov
        )






# ---------------------------------------------------------------------------
# provenance capture


def _ensure_provenance(
    ctx: RunContext,
) -> tuple[CodeProvenance, InputProvenance]:
    if ctx.code_provenance is None:
        ctx.code_provenance = capture_code_provenance()
    if ctx.input_provenance is None:
        ctx.input_provenance = capture_input_provenance(ctx)
    return ctx.code_provenance, ctx.input_provenance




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
