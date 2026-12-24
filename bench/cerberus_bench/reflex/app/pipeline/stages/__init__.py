"""Graph-native pipeline stages."""

from __future__ import annotations

from collections.abc import Callable

from cerberus_bench.reflex.ports.lsp import LspClient
from cerberus_bench.reflex.ports.pipeline.stage import Stage

from .derive_call_shapes import DeriveCallShapes
from .derive_chunks import DeriveChunks
from .derive_context import DeriveContext
from .derive_cpg import DeriveCpg
from .derive_external_scip import DeriveExternalScip
from .derive_references import DeriveReferences
from .derive_spans import DeriveSpans
from .derive_structure import DeriveStructure
from .derive_stubresolve import DeriveStubResolve
from .derive_verify import DeriveVerify
from .enrich_inheritance import EnrichInheritance
from .extract_params import ExtractParams
from .infer_call_edges import InferCallEdges
from .resolve_external_calls import ResolveExternalCalls
from .resolve_imports import ResolveImports


def default_stages(
    *,
    lsp_factory: Callable[[], LspClient] | None = None,
) -> dict[str, Stage]:
    """Return the six graph-native stages keyed by their manifest names."""
    return {
        "spans": DeriveSpans(),
        "calls": InferCallEdges(),
        "enrich": EnrichInheritance(),
        "imports": ResolveImports(),
        "params": ExtractParams(),
        "external": ResolveExternalCalls(lsp_factory=lsp_factory),
    }


__all__ = [
    "DeriveCallShapes",
    "DeriveChunks",
    "DeriveContext",
    "DeriveCpg",
    "DeriveExternalScip",
    "DeriveReferences",
    "DeriveSpans",
    "DeriveStructure",
    "DeriveStubResolve",
    "DeriveVerify",
    "EnrichInheritance",
    "ExtractParams",
    "InferCallEdges",
    "ResolveExternalCalls",
    "ResolveImports",
    "default_stages",
]
