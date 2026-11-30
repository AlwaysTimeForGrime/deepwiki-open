"""Deterministic graph operations for benchmark workflows."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .workflow_types import WorkflowEdge


def validate_graph(workflow: Any) -> Any:
    if not workflow.name:
        raise ValueError("workflow name must not be empty")
    if not workflow.nodes:
        raise ValueError("workflow must contain at least one node")

    by_id = {}
    for node in workflow.nodes:
        if node.id in by_id:
            raise ValueError(f"duplicate node id: {node.id}")
        by_id[node.id] = node

    effective = effective_edges(workflow)
    for edge in effective:
        if edge.src not in by_id:
            raise ValueError(f"edge source not found: {edge.src}")
        if edge.dst not in by_id:
            raise ValueError(f"edge destination not found: {edge.dst}")
        if edge.src == edge.dst:
            raise ValueError(f"node '{edge.src}' cannot depend on itself")

    incoming = {node.id: {} for node in workflow.nodes}
    for edge in effective:
        slots = incoming[edge.dst]
        if edge.slot in slots:
            raise ValueError(
                f"node '{edge.dst}' has multiple inputs for slot"
                f" '{edge.slot}'"
            )
        slots[edge.slot] = edge.src

    for node in workflow.nodes:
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

    topological_order(workflow)
    return workflow


def effective_edges(workflow: Any) -> tuple[WorkflowEdge, ...]:
    if workflow.edges:
        return workflow.edges
    return tuple(
        WorkflowEdge(src=left.id, dst=right.id, slot="parent")
        for left, right in zip(workflow.nodes, workflow.nodes[1:])
    )


def incoming_slots(workflow: Any) -> dict[str, dict[str, str]]:
    incoming: dict[str, dict[str, str]] = {node.id: {} for node in workflow.nodes}
    for edge in effective_edges(workflow):
        incoming[edge.dst][edge.slot] = edge.src
    return incoming


def terminal_node_ids(workflow: Any) -> tuple[str, ...]:
    sources = {edge.src for edge in effective_edges(workflow)}
    return tuple(node.id for node in workflow.nodes if node.id not in sources)


def topological_order(workflow: Any) -> tuple[str, ...]:
    incoming_count: dict[str, int] = {node.id: 0 for node in workflow.nodes}
    outgoing: dict[str, list[str]] = {node.id: [] for node in workflow.nodes}
    for edge in effective_edges(workflow):
        incoming_count[edge.dst] += 1
        outgoing[edge.src].append(edge.dst)
    queue = [node.id for node in workflow.nodes if incoming_count[node.id] == 0]
    order: list[str] = []
    while queue:
        current = queue.pop(0)
        order.append(current)
        for destination in outgoing[current]:
            incoming_count[destination] -= 1
            if incoming_count[destination] == 0:
                queue.append(destination)
    if len(order) != len(workflow.nodes):
        raise ValueError("workflow graph contains a cycle")
    return tuple(order)


def graph_digest(workflow: Any) -> str:
    payload = {
        "name": workflow.name,
        "nodes": [node.model_dump(mode="json") for node in workflow.nodes],
        "edges": [edge.model_dump(mode="json") for edge in effective_edges(workflow)],
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
