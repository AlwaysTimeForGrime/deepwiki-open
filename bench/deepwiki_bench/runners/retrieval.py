"""Live retrieval runner: corpus, chunks, embeddings, ranking, artifacts."""

from __future__ import annotations

import json
import math
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import cost, metrics as metric_helpers, runio, stats
from ..chunking import build_chunker
from ..config import RunSpec
from ..corpus import build_corpus, discover_files
from ..evaluators.retrieval import RetrievalEvaluator
from ..models import Chunk, Query, RankedResult, SourceFile, Usage
from ..queries import QueryDataset

Progress = Callable[[str, int, int], None]


@dataclass(frozen=True)
class PreparedRetrieval:
    files: tuple[SourceFile, ...]
    chunks: tuple[Chunk, ...]
    queries: tuple[Query, ...]
    query_digest: str
    groups: Mapping[str, tuple[int, ...]]


@dataclass(frozen=True)
class RunResult:
    run_dir: Path
    manifest: dict[str, Any]
    metrics: dict[str, float]
    intervals: dict[str, tuple[float, float]]
    per_query: dict[str, dict[str, float]]
    baseline_metrics: dict[str, float]
    ranked: tuple[RankedResult, ...]
    usage: Usage


class RetrievalRunner:
    name = "retrieval"

    def prepare(self, spec: RunSpec, *, progress: Progress | None = None) -> PreparedRetrieval:
        if spec.questions is None:
            raise ValueError("retrieval requires a questions file")
        if progress:
            progress("scan", 0, 1)
        raw_max_files = spec.parameters.get("max_files")
        max_files = int(raw_max_files) if raw_max_files is not None else None
        files = discover_files(
            spec.repository,
            suffixes=_extensions(spec),
            stride=spec.stride,
            max_files=max_files,
            exclude=tuple(str(item) for item in spec.parameters.get("exclude", ())),
        )
        if not files:
            raise ValueError(f"no source files found in {spec.repository}")
        if progress:
            progress("scan", 1, 1)
            progress("chunk", 0, len(files))

        chunker = build_chunker(
            spec.chunker,
            budget=spec.budget,
            word_budget=spec.word_budget,
            word_overlap=spec.word_overlap,
        )
        corpus = build_corpus(spec.repository, files=files, chunker=chunker)
        if not corpus.chunks:
            raise ValueError("chunking produced no chunks")
        if progress:
            progress("chunk", len(files), len(files))

        dataset = QueryDataset.load(spec.questions)
        queries = dataset.queries
        if not queries:
            raise ValueError("query set is empty")

        groups: dict[str, list[int]] = {}
        for index, chunk in enumerate(corpus.chunks):
            groups.setdefault(chunk.file, []).append(index)

        return PreparedRetrieval(
            files=corpus.files,
            chunks=corpus.chunks,
            queries=queries,
            query_digest=dataset.digest,
            groups={file: tuple(indices) for file, indices in groups.items()},
        )

    def run(
        self,
        spec: RunSpec,
        provider: Any,
        *,
        prepared: PreparedRetrieval | None = None,
        progress: Progress | None = None,
        on_run_dir: Callable[[Path], None] | None = None,
    ) -> RunResult:
        if spec.provider is None or spec.model is None:
            raise ValueError("retrieval requires provider and model")
        prepared = prepared or self.prepare(spec, progress=progress)
        run_dir = runio.create_run_dir(
            spec.out_dir or Path("runs"),
            recipe="retrieval",
            repository=spec.repository,
            name=spec.name,
        )
        manifest: dict[str, Any] = _manifest_base(spec, prepared)
        manifest["run_id"] = run_dir.name
        runio.write_json(run_dir / "manifest.json", manifest)
        try:
            if on_run_dir is not None:
                on_run_dir(run_dir)
            if progress:
                progress("embed-documents", 0, len(prepared.chunks))
            vectors = _document_vectors(spec, provider, prepared)
            if len(vectors) != len(prepared.chunks):
                raise RuntimeError(
                    f"provider returned {len(vectors)} document vectors for {len(prepared.chunks)} chunks"
                )
            if progress:
                progress("embed-documents", len(prepared.chunks), len(prepared.chunks))
                progress("embed-queries", 0, len(prepared.queries))
            query_vectors = provider.embed_queries([query.text for query in prepared.queries])
            if len(query_vectors) != len(prepared.queries):
                raise RuntimeError(
                    f"provider returned {len(query_vectors)} query vectors for {len(prepared.queries)} queries"
                )
            if progress:
                progress("embed-queries", len(prepared.queries), len(prepared.queries))
                progress("score", 0, len(prepared.queries))

            ranked = _rank(prepared, vectors, query_vectors, top_k=spec.top_k)
            if progress:
                progress("score", len(prepared.queries), len(prepared.queries))

            metrics, per_query = _score(prepared, ranked, spec.k_values)
            intervals = {
                name: stats.bootstrap_ci([row[name] for row in per_query.values()])
                for name in metrics
            }
            baseline_metrics = _baseline_metrics(spec.baseline)
            usage = _usage(spec, provider, prepared)

            if progress:
                progress("write", 0, 1)
            artifacts = _write_artifacts(
                run_dir,
                spec=spec,
                prepared=prepared,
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
                    "metrics": metrics,
                    "intervals": {name: [low, high] for name, (low, high) in intervals.items()},
                    "baseline": _baseline_payload(baseline_metrics, metrics),
                    "usage": usage.model_dump(mode="json"),
                    "artifacts": artifacts,
                }
            )
            runio.write_json(run_dir / "manifest.json", manifest)
            if progress:
                progress("write", 1, 1)
            return RunResult(
                run_dir=run_dir,
                manifest=manifest,
                metrics=metrics,
                intervals=intervals,
                per_query=per_query,
                baseline_metrics=baseline_metrics,
                ranked=ranked,
                usage=usage,
            )
        except KeyboardInterrupt:
            manifest.update(
                {
                    "status": "cancelled",
                    "errors": [{"code": "cancelled", "message": "interrupted", "hint": ""}],
                }
            )
            runio.write_json(run_dir / "manifest.json", manifest)
            raise
        except Exception as exc:
            manifest.update(
                {
                    "status": "failed",
                    "errors": [{"code": "provider_error", "message": str(exc), "hint": ""}],
                }
            )
            runio.write_json(run_dir / "manifest.json", manifest)
            raise


def _extensions(spec: RunSpec) -> tuple[str, ...]:
    raw = spec.parameters.get("extensions", ".rs")
    values = (raw,) if isinstance(raw, str) else tuple(raw) if isinstance(raw, (list, tuple)) else ()
    suffixes = tuple(
        value if str(value).startswith(".") else f".{value}"
        for value in (str(item).strip().lower() for item in values)
        if value
    )
    if not suffixes:
        raise ValueError("at least one corpus extension is required")
    return suffixes


def _document_vectors(spec: RunSpec, provider: Any, prepared: PreparedRetrieval) -> list[list[float]]:
    if spec.provider == "voyage-context" and hasattr(provider, "embed_document_groups"):
        # Groups are emitted by first chunk index, which is the corpus order.
        # The flattened provider response must be mapped back to chunk indices;
        # sorting group names alone would silently permute vectors.
        files = sorted(prepared.groups, key=lambda file: prepared.groups[file][0])
        groups = [[prepared.chunks[index].text for index in prepared.groups[file]] for file in files]
        vectors = list(provider.embed_document_groups(groups))
        expected = sum(len(group) for group in groups)
        if len(vectors) != expected:
            raise RuntimeError(
                f"provider returned {len(vectors)} grouped document vectors for {expected} chunks"
            )
        mapped: list[list[float] | None] = [None] * len(prepared.chunks)
        position = 0
        for file in files:
            for chunk_index in prepared.groups[file]:
                mapped[chunk_index] = vectors[position]
                position += 1
        if any(vector is None for vector in mapped):
            raise RuntimeError("grouped embedding response did not cover every chunk")
        return [vector for vector in mapped if vector is not None]
    return list(provider.embed_documents([chunk.text for chunk in prepared.chunks]))


def _rank(
    prepared: PreparedRetrieval,
    document_vectors: Sequence[Sequence[float]],
    query_vectors: Sequence[Sequence[float]],
    *,
    top_k: int,
) -> tuple[RankedResult, ...]:
    import numpy as np

    matrix = np.asarray(document_vectors, dtype=np.float32)
    queries = np.asarray(query_vectors, dtype=np.float32)
    if matrix.ndim != 2 or queries.ndim != 2 or matrix.shape[1] != queries.shape[1]:
        raise ValueError("embedding dimensions do not align")

    matrix_norm = np.linalg.norm(matrix, axis=1, keepdims=True)
    query_norm = np.linalg.norm(queries, axis=1, keepdims=True)
    matrix = matrix / np.maximum(matrix_norm, 1e-12)
    queries = queries / np.maximum(query_norm, 1e-12)
    scores = queries @ matrix.T

    ranked: list[RankedResult] = []
    for query_index, query in enumerate(prepared.queries):
        order = np.argsort(-scores[query_index])[:top_k]
        for rank, chunk_index in enumerate(order, start=1):
            ranked.append(
                RankedResult(
                    query_id=query.id,
                    chunk=prepared.chunks[int(chunk_index)],
                    score=float(scores[query_index, int(chunk_index)]),
                    rank=rank,
                    backend="cosine",
                )
            )
    return tuple(ranked)


def _score(
    prepared: PreparedRetrieval,
    ranked: Sequence[RankedResult],
    k_values: Sequence[int],
) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    by_query: dict[str, list[RankedResult]] = {}
    for result in ranked:
        by_query.setdefault(result.query_id, []).append(result)
    metric_result, _ = RetrievalEvaluator(k_values=k_values).evaluate(prepared.queries, by_query)
    per_query = {key: dict(value) for key, value in metric_result.per_query.items()}
    for query in prepared.queries:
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
        name: sum(row[name] for row in per_query.values()) / len(prepared.queries)
        for name in names
    }
    return metrics, per_query


def _usage(spec: RunSpec, provider: Any, prepared: PreparedRetrieval) -> Usage:
    input_tokens = int(getattr(provider, "input_tokens", 0) or 0)
    if input_tokens <= 0:
        input_tokens = sum(cost.estimate_tokens(chunk.text) for chunk in prepared.chunks)
        input_tokens += sum(cost.estimate_tokens(query.text) for query in prepared.queries)
    requests = int(getattr(provider, "requests", 0) or 0)
    try:
        price = cost.get_price(spec.provider or "", spec.model or "")
        usd = input_tokens / 1_000_000 * price.input_per_million
    except cost.UnknownModelError:
        usd = 0.0
    return Usage(requests=requests, input_tokens=input_tokens, cost_usd=usd)


def _manifest_base(spec: RunSpec, prepared: PreparedRetrieval) -> dict[str, Any]:
    unit = prepared.chunks[0].budget_unit if prepared.chunks else "chars"
    variants = sorted({chunk.variant for chunk in prepared.chunks})
    strategy = variants[0] if len(variants) == 1 else "mixed"
    fallback_chunks = sum(1 for chunk in prepared.chunks if chunk.variant != spec.chunker)
    return {
        "schema_version": 1,
        "run_id": "",
        "recipe": "retrieval",
        "created_at": runio.datetime.now(runio.timezone.utc).isoformat(),
        "status": "running",
        "parent_run_id": None,
        "repo": {
            "path": str(spec.repository),
            "revision": _git_revision(spec.repository),
            "files": len(prepared.files),
        },
        "queries": {
            "path": str(spec.questions),
            "count": len(prepared.queries),
            "digest": prepared.query_digest,
        },
        "chunking": {
            "strategy": strategy,
            "requested_strategy": spec.chunker,
            "budget": spec.budget,
            "unit": unit,
            "chunks": len(prepared.chunks),
            "variants": variants,
            "fallback_chunks": fallback_chunks,
        },
        "provider": {
            "name": spec.provider,
            "model": spec.model,
            "dimensions": spec.parameters.get("dimensions"),
        },
        "config_digest": spec.identity_digest(),
        "package_version": _package_version(),
        "python_version": _python_version(),
        "usage": {},
        "metrics": {},
        "intervals": {},
        "artifacts": [],
        "errors": [],
    }


def _write_artifacts(
    run_dir: Path,
    *,
    spec: RunSpec,
    prepared: PreparedRetrieval,
    ranked: Sequence[RankedResult],
    metrics: Mapping[str, float],
    intervals: Mapping[str, Sequence[float]],
    per_query: Mapping[str, Mapping[str, float]],
    baseline_metrics: Mapping[str, float],
    usage: Usage,
) -> list[dict[str, Any]]:
    runio.write_config_snapshot(run_dir, spec)
    runio.write_jsonl(run_dir / "chunks.jsonl", (chunk.model_dump(mode="json") for chunk in prepared.chunks))
    runio.write_jsonl(run_dir / "queries.jsonl", (query.model_dump(mode="json") for query in prepared.queries))
    runio.write_jsonl(run_dir / "ranked.jsonl", (result.model_dump(mode="json") for result in ranked))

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
    runio.write_json(
        run_dir / "metrics.json",
        {
            "metrics": dict(metrics),
            "intervals": {name: list(value) for name, value in intervals.items()},
            "baseline": dict(baseline_metrics),
        },
    )

    per_query_rows = []
    for query_id in sorted(per_query):
        row: dict[str, Any] = {"query_id": query_id}
        row.update(per_query[query_id])
        per_query_rows.append(row)
    columns = ["query_id"] + sorted({key for row in per_query_rows for key in row if key != "query_id"})
    runio.write_csv(run_dir / "per_query.csv", per_query_rows, columns)

    artifacts: list[dict[str, Any]] = []
    for name in ("config.toml", "chunks.jsonl", "queries.jsonl", "ranked.jsonl", "metrics.json", "metrics.csv", "per_query.csv"):
        artifacts.append(runio.artifact_ref(run_dir, run_dir / name))

    if spec.report:
        runio.write_report(
            run_dir,
            manifest={"run_id": run_dir.name, "repo": {"path": str(spec.repository), "files": len(prepared.files)},
                      "chunking": {"chunks": len(prepared.chunks)},
                      "provider": {"name": spec.provider, "model": spec.model},
                      "queries": {"count": len(prepared.queries)},
                      "usage": usage.model_dump(mode="json"),
                      "status": "succeeded"},
            metrics=metrics,
            intervals=intervals,
            per_query=per_query,
            query_text={query.id: query.text for query in prepared.queries},
        )
        artifacts.append(runio.artifact_ref(run_dir, run_dir / "report.html"))

    return artifacts


def _baseline_metrics(path: Path | None) -> dict[str, float]:
    if path is None:
        return {}
    target = Path(path)
    if target.is_dir():
        target = target / "metrics.json"
    if not target.exists():
        return {}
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


def _git_revision(repository: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repository), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def _package_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("deepwiki-bench")
    except PackageNotFoundError:
        return "0.1.0"


def _python_version() -> str:
    import platform

    return platform.python_version()
