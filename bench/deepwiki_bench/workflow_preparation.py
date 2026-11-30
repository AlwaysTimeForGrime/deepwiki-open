"""Retrieval input preparation shared by workflow planning and execution."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import cost
from .config import RunSpec
from .provenance import capture_input_provenance
from .runners.retrieval import PreparedRetrieval, RetrievalRunner
from .workflow_types import RunContext

if TYPE_CHECKING:
    from .workflow_nodes import RetrieveNode


def retrieval_spec(ctx: RunContext, node: RetrieveNode) -> RunSpec:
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
        baseline=resolve_baseline(ctx, node.baseline),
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


def retrieval_prepared(
    ctx: RunContext, node: RetrieveNode
) -> tuple[RunSpec, PreparedRetrieval]:
    spec = retrieval_spec(ctx, node)
    return spec, _prepared_for(ctx, spec)


def average_chunk_tokens(chunks: Sequence[Any]) -> int:
    if not chunks:
        return 0
    total = sum(cost.estimate_tokens(chunk.text) for chunk in chunks)
    return max(1, round(total / len(chunks)))


def resolve_baseline(ctx: RunContext, value: str | None) -> Path | None:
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
