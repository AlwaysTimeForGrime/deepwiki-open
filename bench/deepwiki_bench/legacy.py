"""Compatibility boundaries for the legacy evaluation entry points.

This module intentionally contains no provider imports.  It accepts already
materialized results and delegates scoring to the package's offline evaluators;
operations that would need a provider or a missing live artifact fail loudly.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cache_compat import read_decider_jsonl
from .evaluators import PurityEvaluator, RetrievalEvaluator
from .models import MetricResult, Query, RankedResult


class OfflineOnlyError(RuntimeError):
    """Raised when a legacy operation would require a provider or live artifact."""


@dataclass(frozen=True)
class WrapperMetadata:
    """Stable metadata describing a legacy wrapper invocation."""

    entry_point: str
    script: str
    mode: str = "offline"
    network: str = "disabled"
    schema_version: int = 1

    @property
    def evaluator_name(self) -> str:
        return self.entry_point.removesuffix(".py")


def _manifest_path(manifest_path: str | Path | None) -> Path:
    if manifest_path is not None:
        return Path(manifest_path)
    return Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "legacy" / "cli-manifest.json"


def _load_manifest(manifest_path: str | Path | None = None) -> Mapping[str, Any]:
    path = _manifest_path(manifest_path)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise OfflineOnlyError(f"legacy CLI manifest is unavailable: {path}") from exc


def manifest_entry(entry_point: str, *, manifest_path: str | Path | None = None) -> Mapping[str, Any]:
    """Return the manifest entry for a legacy script without changing its values."""
    entries = _load_manifest(manifest_path).get("entry_points", {})
    if entry_point not in entries:
        raise KeyError(entry_point)
    return entries[entry_point]


def wrapper_metadata(entry_point: str, *, manifest_path: str | Path | None = None) -> WrapperMetadata:
    """Build deterministic metadata from the sanitized legacy manifest."""
    entry = manifest_entry(entry_point, manifest_path=manifest_path)
    return WrapperMetadata(entry_point=entry_point, script=entry["script"])


def evaluate_retrieval(
    queries: Sequence[Query],
    ranked: Mapping[str, Sequence[RankedResult]] | None = None,
    *,
    k_values: Sequence[int] = (1, 5, 10),
) -> tuple[MetricResult, Any]:
    """Evaluate cached ranked results using the package retrieval evaluator."""
    if ranked is None:
        raise OfflineOnlyError("retrieval requires cached ranked results in offline mode")
    return RetrievalEvaluator(k_values=k_values).evaluate(queries, ranked)


def evaluate_purity(
    queries: Sequence[Query],
    ranked: Mapping[str, Sequence[RankedResult]] | None = None,
    *,
    k_values: Sequence[int] = (1, 5, 10),
    tokenizer: Any = None,
) -> tuple[MetricResult, Any]:
    """Evaluate cached ranked chunks using the package purity evaluator."""
    if ranked is None:
        raise OfflineOnlyError("purity requires cached ranked results in offline mode")
    evaluator = PurityEvaluator(k_values=k_values) if tokenizer is None else PurityEvaluator(k_values=k_values, tokenizer=tokenizer)
    return evaluator.evaluate(queries, ranked)


def evaluate_rerank(
    queries: Sequence[Query],
    ranked: Mapping[str, Sequence[RankedResult]] | None = None,
    *,
    k_values: Sequence[int] = (1, 5, 10),
) -> tuple[MetricResult, Any]:
    """Score an already cached reranked order; never invoke a rerank service."""
    if ranked is None:
        raise OfflineOnlyError("rerank requires a cached reranked artifact in offline mode")
    return evaluate_retrieval(queries, ranked, k_values=k_values)


def evaluate_decider(source: Any | None = None) -> dict[tuple[int, int], tuple[float, int]]:
    """Read a cached legacy Decider JSONL artifact without scoring missing pairs."""
    if source is None:
        raise OfflineOnlyError("Decider scoring requires a cached JSONL artifact in offline mode")
    return read_decider_jsonl(source)


class Decider:
    """Compatibility facade for the provider-backed legacy Decider."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.args = args
        self.kwargs = kwargs

    def score(self, query: str, candidates: Sequence[str]) -> Any:
        raise OfflineOnlyError("Decider scoring requires a provider or cached live artifact")


# Script-oriented spellings retained for callers during migration.
eval_retrieval = evaluate_retrieval
eval_rerank = evaluate_rerank
eval_purity = evaluate_purity
eval_decider_rerank = evaluate_decider
eval_decider_packed = evaluate_decider
legacy_retrieval = evaluate_retrieval
legacy_rerank = evaluate_rerank
legacy_purity = evaluate_purity
legacy_decider = evaluate_decider
retrieval = evaluate_retrieval
rerank = evaluate_rerank
purity = evaluate_purity
lookup_manifest = manifest_entry
metadata = wrapper_metadata


__all__ = [
    "Decider",
    "OfflineOnlyError",
    "WrapperMetadata",
    "eval_decider_packed",
    "eval_decider_rerank",
    "eval_purity",
    "eval_rerank",
    "eval_retrieval",
    "evaluate_decider",
    "evaluate_purity",
    "evaluate_rerank",
    "evaluate_retrieval",
    "legacy_decider",
    "legacy_purity",
    "legacy_rerank",
    "legacy_retrieval",
    "lookup_manifest",
    "manifest_entry",
    "metadata",
    "purity",
    "rerank",
    "retrieval",
    "wrapper_metadata",
]
