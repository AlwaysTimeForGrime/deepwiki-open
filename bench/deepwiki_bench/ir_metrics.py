"""Adapter for standard single-label retrieval metrics.

This module deliberately accepts simple query/document mappings and delegates
standard qrels/run evaluation to ``ir-measures``.  DeepWiki's span-aware
metrics remain in :mod:`deepwiki_bench.metrics` and are not converted here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeAlias

from .models import MetricResult

Qrels: TypeAlias = Mapping[str, Mapping[str, int]]
Run: TypeAlias = Mapping[str, Sequence[str]]


def evaluate_ir_metrics(
    qrels: Qrels,
    run: Run,
    *,
    k_values: Sequence[int] = (1, 5, 10),
) -> MetricResult:
    """Evaluate recall cutoffs and reciprocal rank with ``ir-measures``.

    ``qrels`` maps query IDs to document IDs and integer relevance labels;
    ``run`` maps query IDs to document IDs in descending rank order.  This is
    an adapter for standard retrieval evaluation only, not DeepWiki span
    overlap evaluation.
    """
    if not k_values or any(k < 1 for k in k_values):
        raise ValueError("k_values must contain positive cutoffs")

    import ir_measures

    measures = [ir_measures.Recall(cutoff=k) for k in k_values] + [ir_measures.RR()]
    qrel_rows = [
        ir_measures.Qrel(query_id, doc_id, relevance)
        for query_id, documents in qrels.items()
        for doc_id, relevance in documents.items()
    ]
    run_rows = [
        ir_measures.ScoredDoc(query_id, doc_id, len(documents) - rank)
        for query_id, documents in run.items()
        for rank, doc_id in enumerate(documents)
    ]

    calculated = ir_measures.calc(measures, qrel_rows, run_rows)
    aggregate = calculated.aggregated
    if not isinstance(aggregate, dict):
        raise TypeError("ir-measures returned a scalar for multiple measures")
    per_query_rows = calculated.per_query
    metrics = {
        f"recall@{k}": float(aggregate[measure])
        for k, measure in zip(k_values, measures[:-1], strict=True)
    }
    metrics["mrr"] = float(aggregate[measures[-1]])

    per_query: dict[str, dict[str, float]] = {query_id: {} for query_id in qrels}
    for row in per_query_rows:
        query_values = per_query.setdefault(row.query_id, {})
        if row.measure == measures[-1]:
            query_values["rr"] = float(row.value)
        else:
            cutoff = next(k for k, measure in zip(k_values, measures[:-1], strict=True) if row.measure == measure)
            query_values[f"recall@{cutoff}"] = float(row.value)
    return MetricResult(metrics=metrics, per_query=per_query)
