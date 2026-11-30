"""Run lifecycle, persistence, and usage accounting for workflow execution."""

from __future__ import annotations

from typing import Protocol

from . import cost, runio
from .models import Usage
from .provenance import CodeProvenance, InputProvenance
from .workflow_node_support import injected_provider, resolve_provider
from .workflow_nodes import (
    DeciderNode,
    GenerateNode,
    RerankNode,
    RetrieveNode,
    WorkflowNode,
)
from .workflow_types import (
    NodeOutput,
    NodeRunRecord,
    RunContext,
    WorkflowPlan,
    WorkflowRun,
    WorkflowRunError,
)


class _WorkflowGraph(Protocol):
    name: str
    nodes: tuple[WorkflowNode, ...]

    def graph_digest(self) -> str: ...

    def _incoming_slots(self) -> dict[str, dict[str, str]]: ...


def execute_workflow(
    workflow: _WorkflowGraph,
    ctx: RunContext,
    plan: WorkflowPlan,
    name: str | None,
    code_prov: CodeProvenance,
    input_prov: InputProvenance,
) -> WorkflowRun:
    if plan.graph_digest != workflow.graph_digest():
        raise ValueError("workflow plan does not match this workflow graph")

    order = plan.order
    by_id: dict[str, WorkflowNode] = {node.id: node for node in workflow.nodes}
    incoming = workflow._incoming_slots()

    for node_id in order:
        resolve_provider(ctx, by_id[node_id])

    workflow_dir = runio.create_run_dir(
        ctx.out_dir,
        recipe=workflow.name,
        repository=ctx.repo,
        name=name,
    )
    started_at = runio.datetime.now(runio.timezone.utc).isoformat()
    runio.write_json(
        workflow_dir / "manifest.json",
        {
            "schema_version": 1,
            "run_id": workflow_dir.name,
            "recipe": workflow.name,
            "created_at": started_at,
            "status": "running",
            "parent_run_id": None,
            "workflow": workflow.name,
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
            workflow=workflow.name,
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
        _write_run_manifest(run, workflow.name)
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
            workflow=workflow.name,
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
        _write_run_manifest(run, workflow.name)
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


def _usage_from_provider(ctx: RunContext, node: WorkflowNode) -> Usage:
    provider = injected_provider(ctx, node)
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


def _node_provider_model(node: WorkflowNode) -> tuple[str | None, str | None]:
    if isinstance(node, RetrieveNode):
        return node.provider, node.model
    if isinstance(node, RerankNode):
        return "voyage", node.model
    if isinstance(node, GenerateNode):
        return "openai", node.model
    if isinstance(node, DeciderNode):
        return node.provider, node.model
    return None, None
