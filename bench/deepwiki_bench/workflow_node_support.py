"""Small runtime helpers shared by workflow node implementations."""

from __future__ import annotations

from typing import Any

from .workflow_types import NodeOutput, RunContext


def resolve_provider(ctx: RunContext, node: Any) -> Any | None:
    """Resolve node-specific injection, kind fallback, or node-built provider."""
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


def require_run_input(
    node_id: str, inputs: dict[str, NodeOutput], *, slot: str
) -> NodeOutput:
    value = inputs.get(slot)
    if value is None:
        raise ValueError(f"node '{node_id}' is missing input slot '{slot}'")
    return value
