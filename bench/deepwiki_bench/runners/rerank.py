"""Rerank runner: reorder a parent retrieval run's top candidates.

The runner is render-free and transport-free. A reranker is injected by the
caller and only has to implement::

    rank(query, candidates, *, top_k) -> Sequence[int]

The returned integers are indices into ``candidates`` in relevance order. The
child run keeps a reference to its parent for chunks and queries instead of
duplicating them.
"""

from __future__ import annotations

import hashlib
import json
import operator
import platform
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from .. import cost, metrics as metric_helpers, runio, stats
from ..evaluators.retrieval import RetrievalEvaluator
from ..models import Query, RankedResult, Usage

PROVIDER = "voyage"
DEFAULT_K_VALUES = (1, 5, 10)


@dataclass(frozen=True)
class RerankResult:
    child_dir: Path
    manifest: dict[str, Any]
    metrics: dict[str, float]
    intervals: dict[str, tuple[float, float]]
    per_query: dict[str, dict[str, float]]
    usage: Usage
    ranked: tuple[RankedResult, ...]


@dataclass(frozen=True)
class _ParentRun:
    run_dir: Path
    manifest: dict[str, Any]
    queries: tuple[Query, ...]
    ranked_by_query: Mapping[str, tuple[RankedResult, ...]]


class RerankRunner:
    name = "rerank"

    def run(
        self,
        parent_run_dir: Path,
        *,
        out_dir: Path,
        model: str = "rerank-3",
        top_k: int = 20,
        name: str | None = None,
        reranker: Any = None,
        baseline: Path | None = None,
    ) -> RerankResult:
        if reranker is None:
            raise ValueError("rerank requires an injected reranker")
        if top_k < 1:
            raise ValueError("top_k must be positive")
        if not model:
            raise ValueError("model must not be empty")

        parent = _load_parent(Path(parent_run_dir))
        parent_run_id = str(parent.manifest.get("run_id") or parent.run_dir.name)
        repository = str(parent.manifest.get("repo", {}).get("path", ""))
        child_dir = runio.create_run_dir(out_dir, recipe="rerank", repository=repository, name=name)
        manifest = _manifest_base(
            parent,
            run_id=child_dir.name,
            parent_run_id=parent_run_id,
            model=model,
            top_k=top_k,
        )
        runio.write_json(child_dir / "manifest.json", manifest)

        try:
            ranked = _rerank(parent, reranker, top_k=top_k)
            metrics, per_query = _score(parent.queries, ranked, DEFAULT_K_VALUES)
            intervals = {
                metric: stats.bootstrap_ci([row[metric] for row in per_query.values()])
                for metric in metrics
            }
            baseline_metrics = _baseline_metrics(baseline)
            usage = _usage(reranker, model)
            artifacts = _write_artifacts(
                child_dir,
                parent=parent,
                model=model,
                ranked=ranked,
                metrics=metrics,
                intervals=intervals,
                per_query=per_query,
                baseline_metrics=baseline_metrics,
                usage=usage,
            )

            manifest.update(
                {
                    "status": "succeeded",
                    "usage": usage.model_dump(mode="json"),
                    "metrics": metrics,
                    "intervals": {key: [low, high] for key, (low, high) in intervals.items()},
                    "baseline": _baseline_payload(baseline_metrics, metrics),
                    "artifacts": artifacts,
                }
            )
            runio.write_json(child_dir / "manifest.json", manifest)
            return RerankResult(
                child_dir=child_dir,
                manifest=manifest,
                metrics=metrics,
                intervals=intervals,
                per_query=per_query,
                usage=usage,
                ranked=ranked,
            )
        except Exception as exc:
            manifest.update(
                {
                    "status": "failed",
                    "errors": [
                        {
                            "code": "validation_error" if isinstance(exc, ValueError) else "provider_error",
                            "message": str(exc),
                            "hint": "",
                        }
                    ],
                }
            )
            runio.write_json(child_dir / "manifest.json", manifest)
            raise


def _load_parent(run_dir: Path) -> _ParentRun:
    if not run_dir.is_dir():
        raise ValueError(f"parent run directory not found: {run_dir}")
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        raise ValueError(f"parent run has no manifest.json: {run_dir}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read parent manifest: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError("parent manifest must be a JSON object")

    queries = _load_queries(run_dir)
    ranked_by_query = _load_ranked(run_dir)
    return _ParentRun(
        run_dir=run_dir,
        manifest=manifest,
        queries=queries,
        ranked_by_query=ranked_by_query,
    )


def _load_queries(run_dir: Path) -> tuple[Query, ...]:
    path = run_dir / "queries.jsonl"
    if not path.exists():
        raise ValueError(f"parent run has no queries.jsonl: {run_dir}")
    queries: list[Query] = []
    seen: set[str] = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            query = Query.model_validate(json.loads(line))
        except ValueError as exc:
            raise ValueError(f"invalid query at {path}:{line_number}: {exc}") from exc
        if query.id in seen:
            raise ValueError(f"duplicate query id in parent: {query.id}")
        seen.add(query.id)
        queries.append(query)
    if not queries:
        raise ValueError("parent run has no queries")
    return tuple(queries)


def _load_ranked(run_dir: Path) -> dict[str, tuple[RankedResult, ...]]:
    path = run_dir / "ranked.jsonl"
    if not path.exists():
        raise ValueError(f"parent run has no ranked.jsonl: {run_dir}")
    grouped: dict[str, list[RankedResult]] = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            result = RankedResult.model_validate(json.loads(line))
        except ValueError as exc:
            raise ValueError(f"invalid ranked result at {path}:{line_number}: {exc}") from exc
        grouped.setdefault(result.query_id, []).append(result)
    if not grouped:
        raise ValueError("parent run has no ranked results")
    for results in grouped.values():
        results.sort(key=lambda result: result.rank)
    return {query_id: tuple(results) for query_id, results in grouped.items()}


def _rerank(parent: _ParentRun, reranker: Any, *, top_k: int) -> tuple[RankedResult, ...]:
    ranked: list[RankedResult] = []
    for query in parent.queries:
        candidates = parent.ranked_by_query.get(query.id, ())[:top_k]
        if not candidates:
            continue
        order = reranker.rank(
            query.text,
            [candidate.chunk.text for candidate in candidates],
            top_k=top_k,
        )
        indices = _validate_order(order, len(candidates), query.id)
        for position, index in enumerate(indices, start=1):
            ranked.append(
                RankedResult(
                    query_id=query.id,
                    chunk=candidates[index].chunk,
                    score=1.0 / position,
                    rank=position,
                    backend="rerank",
                )
            )
    return tuple(ranked)


def _validate_order(order: Any, candidate_count: int, query_id: str) -> list[int]:
    if isinstance(order, (str, bytes, bytearray)):
        raise ValueError(f"reranker returned text instead of indices for query {query_id!r}")
    try:
        raw = list(order)
    except TypeError as exc:
        raise ValueError(f"reranker returned a non-sequence for query {query_id!r}") from exc
    if len(raw) > candidate_count:
        raise ValueError(
            f"reranker returned {len(raw)} indices for {candidate_count} candidates "
            f"(query {query_id!r})"
        )

    seen: set[int] = set()
    indices: list[int] = []
    for value in raw:
        if isinstance(value, bool):
            raise ValueError(f"reranker returned a boolean index for query {query_id!r}")
        try:
            index = operator.index(value)
        except TypeError as exc:
            raise ValueError(
                f"reranker returned a non-integer index {value!r} for query {query_id!r}"
            ) from exc
        if index < 0 or index >= candidate_count:
            raise ValueError(
                f"reranker index {index} is out of range 0..{candidate_count - 1} "
                f"(query {query_id!r})"
            )
        if index in seen:
            raise ValueError(f"reranker returned duplicate index {index} (query {query_id!r})")
        seen.add(index)
        indices.append(index)
    return indices


def _score(
    queries: Sequence[Query],
    ranked: Sequence[RankedResult],
    k_values: Sequence[int],
) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    by_query: dict[str, list[RankedResult]] = {}
    for result in ranked:
        by_query.setdefault(result.query_id, []).append(result)
    metric_result, _ = RetrievalEvaluator(k_values=k_values).evaluate(queries, by_query)
    per_query = {key: dict(value) for key, value in metric_result.per_query.items()}
    for query in queries:
        row = per_query.setdefault(query.id, {})
        hit_rank = next(
            (
                index + 1
                for index, result in enumerate(by_query.get(query.id, ()))
                if metric_helpers.first_line_hit(result.chunk, query)
            ),
            None,
        )
        for k in k_values:
            row[f"first_line_recall@{k}"] = float(hit_rank is not None and hit_rank <= k)

    names = [f"recall@{k}" for k in k_values] + ["mrr"] + [f"first_line_recall@{k}" for k in k_values]
    metrics = {
        metric: sum(row[metric] for row in per_query.values()) / len(queries)
        for metric in names
    }
    return metrics, per_query


def _usage(reranker: Any, model: str) -> Usage:
    requests = int(getattr(reranker, "requests", 0) or 0)
    input_tokens = int(getattr(reranker, "input_tokens", 0) or 0)
    try:
        price = cost.get_price(PROVIDER, model)
        cost_usd = (
            input_tokens / 1_000_000 * price.input_per_million
            + requests * price.per_request
        )
    except cost.UnknownModelError:
        cost_usd = 0.0
    return Usage(requests=requests, input_tokens=input_tokens, cost_usd=cost_usd)


def _manifest_base(
    parent: _ParentRun,
    *,
    run_id: str,
    parent_run_id: str,
    model: str,
    top_k: int,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "run_id": run_id,
        "recipe": "rerank",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "parent_run_id": parent_run_id,
        "repo": dict(parent.manifest.get("repo") or {}),
        "queries": dict(parent.manifest.get("queries") or {}),
        "chunking": dict(parent.manifest.get("chunking") or {}),
        "provider": {"name": PROVIDER, "model": model, "dimensions": None},
        "config_digest": _config_digest(model=model, top_k=top_k),
        "package_version": _package_version(),
        "python_version": _python_version(),
        "usage": {},
        "metrics": {},
        "intervals": {},
        "baseline": {},
        "artifacts": [],
        "errors": [],
    }


def _write_artifacts(
    run_dir: Path,
    *,
    parent: _ParentRun,
    model: str,
    ranked: Sequence[RankedResult],
    metrics: Mapping[str, float],
    intervals: Mapping[str, Sequence[float]],
    per_query: Mapping[str, Mapping[str, float]],
    baseline_metrics: Mapping[str, float],
    usage: Usage,
) -> list[dict[str, Any]]:
    written: list[str] = []

    parent_config = parent.run_dir / "config.toml"
    if parent_config.exists():
        shutil.copyfile(parent_config, run_dir / "config.toml")
        written.append("config.toml")

    runio.write_jsonl(run_dir / "ranked.jsonl", (result.model_dump(mode="json") for result in ranked))
    written.append("ranked.jsonl")

    metric_rows = [
        {
            "metric": name,
            "value": metrics[name],
            "ci_low": intervals.get(name, (0.0, 0.0))[0],
            "ci_high": intervals.get(name, (0.0, 0.0))[1],
            "baseline": baseline_metrics.get(name, ""),
        }
        for name in sorted(metrics)
    ]
    runio.write_csv(
        run_dir / "metrics.csv",
        metric_rows,
        ["metric", "value", "ci_low", "ci_high", "baseline"],
    )
    written.append("metrics.csv")

    runio.write_json(
        run_dir / "metrics.json",
        {
            "metrics": dict(metrics),
            "intervals": {name: list(value) for name, value in intervals.items()},
            "baseline": dict(baseline_metrics),
        },
    )
    written.append("metrics.json")

    per_query_rows = []
    for query_id in sorted(per_query):
        row: dict[str, Any] = {"query_id": query_id}
        row.update(per_query[query_id])
        per_query_rows.append(row)
    columns = ["query_id"] + sorted({key for row in per_query_rows for key in row if key != "query_id"})
    runio.write_csv(run_dir / "per_query.csv", per_query_rows, columns)
    written.append("per_query.csv")

    runio.write_report(
        run_dir,
        manifest={
            "run_id": run_dir.name,
            "recipe": "rerank",
            "repo": dict(parent.manifest.get("repo") or {}),
            "chunking": dict(parent.manifest.get("chunking") or {}),
            "provider": {"name": PROVIDER, "model": model},
            "queries": {"count": len(parent.queries)},
            "usage": usage.model_dump(mode="json"),
            "status": "succeeded",
        },
        metrics=metrics,
        intervals=intervals,
        per_query=per_query,
        query_text={query.id: query.text for query in parent.queries},
    )
    written.append("report.html")

    return [runio.artifact_ref(run_dir, run_dir / name) for name in written]


def _baseline_metrics(path: Path | None) -> dict[str, float]:
    if path is None:
        return {}
    target = Path(path)
    if not target.exists():
        raise ValueError(f"baseline not found: {target}")
    if target.is_dir():
        target = target / "metrics.json"
        if not target.exists():
            raise ValueError(f"baseline run has no metrics.json: {target.parent}")
    payload = json.loads(target.read_text(encoding="utf-8"))
    raw = payload.get("metrics", payload)
    return {str(key): float(value) for key, value in raw.items() if isinstance(value, (int, float))}


def _baseline_payload(baseline: Mapping[str, float], current: Mapping[str, float]) -> dict[str, Any]:
    return {
        "metrics": dict(baseline),
        "deltas": {
            name: float(current[name] - baseline[name])
            for name in current
            if name in baseline
        },
    }


def _config_digest(*, model: str, top_k: int) -> str:
    payload = {"provider": PROVIDER, "model": model, "top_k": top_k}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _package_version() -> str:
    try:
        return version("deepwiki-bench")
    except PackageNotFoundError:
        return "0.1.0"


def _python_version() -> str:
    return platform.python_version()
