"""Small runtime helpers shared by workflow node implementations."""

from __future__ import annotations

from typing import Any, Protocol

from .workflow_types import NodeOutput, RunContext


class ProviderNode(Protocol):
    id: str
    kind: str | None

    def build_provider(self) -> Any | None: ...


def injected_provider(ctx: RunContext, node: ProviderNode) -> Any | None:
    """Return an injected provider without building or mutating provider state."""
    provider = ctx.providers.get(node.id)
    if provider is not None:
        return provider
    kind = getattr(node, "kind", None)
    if isinstance(kind, str):
        return ctx.providers.get(kind)
    return None


def resolve_provider(ctx: RunContext, node: ProviderNode) -> Any | None:
    """Resolve injected providers first, else build and cache a node provider."""
    provider = injected_provider(ctx, node)
    if provider is not None:
        if ctx.providers.get(node.id) is None:
            ctx.providers[node.id] = provider
        return provider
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
