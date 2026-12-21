"""Linear benchmark pipeline: run stages and assemble one in-memory report."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter_ns
from typing import Any

from . import runio
from .metrics import strict_hit
from .models import Query, RankedResult
from .provenance import capture_code_provenance, capture_input_provenance
from .queries import QueryDataset
from .report import BenchmarkReport, QueryInfo, ReportProvenance, StageReport
from .run_config import RunConfig
from .runners.generate import GenerateResult, GenerateRunner
from .runners.decider import DeciderResult, DeciderRunner
from .runners.purity import PurityResult, PurityRunner
from .runners.rerank import RerankResult, RerankRunner
from .runners.retrieval import RetrievalRunner, RunResult

__all__ = ["PipelineResult", "run_pipeline"]

_CONFIDENCE_LEVEL = 0.95  # Mirrors stats.bootstrap_ci's default.
_IMPLEMENTED_STAGES = ("retrieve", "rerank", "decider", "purity", "generate")


@dataclass(frozen=True)
class PipelineResult:
    """The assembled report and the stages it summarizes."""

    report: BenchmarkReport
    stages: tuple[StageReport, ...]


@dataclass
class _InputContext:
    repo: Path
    questions: Path | None
    out_dir: Path


def run_pipeline(
    config: RunConfig,
    *,
    workspace: Path,
    provider: Any,
    reranker: Any = None,
    generator: Any = None,
    decider: Any = None,
) -> PipelineResult:
    """Run ``config.stages`` in order and build a report without durable output.

    ``workspace`` and its lifetime belong to the caller. ``reranker`` and
    ``generator`` are accepted for stages that later tasks add.
    """
    unsupported = next(
        (stage for stage in config.stages if stage not in _IMPLEMENTED_STAGES), None
    )
    if unsupported is not None:
        raise ValueError(f"pipeline stage {unsupported!r} is not implemented")

    context_map = None
    if config.context_file is not None:
        payload = json.loads(Path(config.context_file).read_text(encoding="utf-8"))
        entries = payload.get("files", payload)
        context_map = {
            (path, int(line)): text
            for path, by_line in entries.items()
            for line, text in by_line.items()
        }

    started = perf_counter_ns()
    result = RetrievalRunner().run(
        config.to_spec(workspace), provider, context_map=context_map
    )
    duration_ms = (perf_counter_ns() - started) / 1_000_000

    dataset = (
        QueryDataset.load(config.questions) if config.questions is not None else None
    )
    query_objects = {query.id: query for query in dataset.queries} if dataset else {}
    query_info = (
        {
            query.id: QueryInfo(
                query_id=query.id,
                text=query.text,
                file=query.target.file,
                start_line=query.target.start_line,
                end_line=query.target.end_line,
            )
            for query in dataset.queries
        }
        if dataset
        else {}
    )

    stages = [
        _retrieval_stage(
            result,
            duration_ms,
            _query_evidence(query_objects, result.ranked),
        )
    ]
    ranked_dir = result.run_dir
    if "rerank" in config.stages:
        started = perf_counter_ns()
        reranked = RerankRunner().run(
            result.run_dir,
            out_dir=workspace,
            model=config.rerank_model,
            top_k=config.rerank_top_n,
            reranker=reranker,
        )
        duration_ms = (perf_counter_ns() - started) / 1_000_000
        stages.append(
            _rerank_stage(
                reranked,
                result,
                duration_ms,
                _query_evidence(query_objects, reranked.ranked),
            )
        )
        ranked_dir = reranked.child_dir
    if "decider" in config.stages:
        started = perf_counter_ns()
        decided = DeciderRunner().run(
            ranked_dir,
            out_dir=workspace,
            provider="perplexity",
            model=config.decider_model,
            # pyrefly: ignore[bad-argument-type]
            mode=config.decider_mode,
            top_k=config.decider_top_k,
            pack_size=config.decider_pack_size,
            k_values=config.k_values,
            decider=decider,
        )
        duration_ms = (perf_counter_ns() - started) / 1_000_000
        stages.append(
            _decider_stage(
                decided,
                duration_ms,
                _query_evidence(query_objects, decided.ranked),
            )
        )
        ranked_dir = decided.child_dir
    if "purity" in config.stages:
        started = perf_counter_ns()
        purity = PurityRunner().run(
            ranked_dir,
            out_dir=workspace,
            k_values=config.k_values,
        )
        duration_ms = (perf_counter_ns() - started) / 1_000_000
        stages.append(_purity_stage(purity, duration_ms))
    if "generate" in config.stages:
        started = perf_counter_ns()
        generated = GenerateRunner().run(
            ranked_dir,
            out_dir=workspace,
            generator=generator,
            modules=config.generate_modules,
        )
        duration_ms = (perf_counter_ns() - started) / 1_000_000
        stages.append(_generate_stage(generated, duration_ms))
    report = _build_report(config, workspace, stages, query_info)
    return PipelineResult(report=report, stages=tuple(stages))


def _query_evidence(
    queries: Mapping[str, Query],
    ranked: Sequence[RankedResult],
) -> dict[str, dict[str, Any]]:
    by_query: dict[str, list[RankedResult]] = {}
    for item in ranked:
        by_query.setdefault(item.query_id, []).append(item)
    evidence: dict[str, dict[str, Any]] = {}
    for query_id, query in queries.items():
        hit = next(
            (
                item
                for item in sorted(by_query.get(query_id, ()), key=lambda item: item.rank)
                if strict_hit(item.chunk, query)
            ),
            None,
        )
        evidence[query_id] = {
            "rank": hit.rank if hit is not None else None,
            "hit": "hit" if hit is not None else "miss",
        }
    return evidence


def _retrieval_stage(
    result: RunResult,
    duration_ms: float,
    query_evidence: Mapping[str, Mapping[str, Any]],
) -> StageReport:
    manifest = result.manifest
    return StageReport(
        name="retrieve",
        metrics=dict(result.metrics),
        intervals=dict(result.intervals),
        per_query={
            query_id: dict(values) for query_id, values in result.per_query.items()
        },
        query_evidence=query_evidence,
        usage=dict(result.usage.model_dump()),
        duration_ms=duration_ms,
        details={
            "files": int(manifest.get("repo", {}).get("files", 0)),
            "chunks": int(manifest.get("chunking", {}).get("chunks", 0)),
        },
    )


def _baseline_details(value: float | None) -> dict[str, Any]:
    if value is None:
        return {}
    return {"baseline": {"recall@5": value}}


def _rerank_stage(
    result: RerankResult,
    retrieval: RunResult,
    duration_ms: float,
    query_evidence: Mapping[str, Mapping[str, Any]],
) -> StageReport:
    return StageReport(
        name="rerank",
        metrics=dict(result.metrics),
        intervals=dict(result.intervals),
        per_query={
            query_id: dict(values) for query_id, values in result.per_query.items()
        },
        query_evidence=query_evidence,
        usage=dict(result.usage.model_dump()),
        duration_ms=duration_ms,
        details=_baseline_details(retrieval.metrics.get("recall@5")),
    )


def _decider_stage(
    result: DeciderResult,
    duration_ms: float,
    query_evidence: Mapping[str, Mapping[str, Any]],
) -> StageReport:
    return StageReport(
        name="decider",
        metrics=dict(result.metrics),
        intervals=dict(result.intervals),
        per_query={
            query_id: dict(values) for query_id, values in result.per_query.items()
        },
        query_evidence=query_evidence,
        usage=dict(result.usage.model_dump()),
        duration_ms=duration_ms,
    )


def _purity_stage(result: PurityResult, duration_ms: float) -> StageReport:
    return StageReport(
        name="purity",
        metrics=dict(result.metrics),
        intervals=dict(result.intervals),
        per_query={
            query_id: dict(values) for query_id, values in result.per_query.items()
        },
        usage=dict(result.usage.model_dump()),
        duration_ms=duration_ms,
    )


def _generate_stage(result: GenerateResult, duration_ms: float) -> StageReport:
    return StageReport(
        name="generate",
        metrics=dict(result.metrics),
        per_query={
            query_id: dict(values) for query_id, values in result.per_query.items()
        },
        usage=dict(result.usage.model_dump()),
        duration_ms=duration_ms,
    )


def _build_report(
    config: RunConfig,
    workspace: Path,
    stages: list[StageReport],
    queries: Mapping[str, QueryInfo],
) -> BenchmarkReport:
    code = capture_code_provenance()
    inputs = capture_input_provenance(
        _InputContext(
            repo=config.repository,
            questions=config.questions,
            out_dir=workspace,
        )
    )
    return BenchmarkReport(
        title=f"Benchmark report: {Path(config.repository).name} / {','.join(config.stages)}",
        run_id=runio.utc_stamp(),
        provenance=ReportProvenance(
            repo_path=inputs.repo_path,
            repo_revision=inputs.repo_revision,
            repo_dirty=inputs.repo_dirty,
            questions_digest=inputs.questions_digest,
            bench_version=code.package_version,
            python_version=code.python_version,
            generated_at=datetime.now(UTC).isoformat(),
        ),
        config=_config_payload(config),
        stages=tuple(stages),
        limitations=_limitations(stages),
        queries=queries,
    )


def _config_payload(config: RunConfig) -> dict[str, Any]:
    return {
        "repository": str(config.repository),
        "questions": str(config.questions) if config.questions is not None else None,
        "stages": list(config.stages),
        "provider": config.provider,
        "model": config.model,
        "dimensions": config.dimensions,
        "chunker": config.chunker,
        "budget": config.budget,
        "word_budget": config.word_budget,
        "word_overlap": config.word_overlap,
        "top_k": config.top_k,
        "k_values": list(config.k_values),
        "stride": config.stride,
        "max_files": config.max_files,
        "extensions": list(config.extensions),
        "exclude": list(config.exclude),
        "max_cost": config.max_cost,
        "rerank_model": config.rerank_model,
        "rerank_top_n": config.rerank_top_n,
        "generate_model": config.generate_model,
        "generate_modules": config.generate_modules,
    }


def _limitations(stages: list[StageReport]) -> tuple[str, ...]:
    retrieve = next((stage for stage in stages if stage.name == "retrieve"), None)
    query_count = len(retrieve.per_query) if retrieve is not None else 0
    files = int(retrieve.details.get("files", 0)) if retrieve is not None else 0
    chunks = int(retrieve.details.get("chunks", 0)) if retrieve is not None else 0
    return (
        f"{query_count} {_plural('query', query_count)} evaluated.",
        f"Confidence intervals: {_CONFIDENCE_LEVEL:.0%} percentile bootstrap.",
        (
            f"Corpus scope: {files} {_plural('file', files)}, "
            f"{chunks} {_plural('chunk', chunks)}."
        ),
        "one repository; synthetic queries",
    )


def _plural(noun: str, count: int) -> str:
    return noun if count == 1 else f"{noun}s"
