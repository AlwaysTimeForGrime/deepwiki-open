"""Generation runner: prompt, answer, and score citations from a parent retrieval run."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import cost, runio, stats
from ..evaluators.generation import GenerationEvaluator
from ..models import Query, RankedResult, Usage

GENERATION_METRICS = (
    "citation_presence",
    "citation_validity",
    "unsupported_citations",
    "cited_symbol_coverage",
)

CONTEXT_CHAR_BUDGET = 12_000
_TRUNCATION_MARK = "\n[truncated]"


@dataclass(frozen=True)
class GenerateResult:
    child_dir: Path
    manifest: dict[str, Any]
    metrics: dict[str, float]
    per_query: dict[str, dict[str, float]]
    answers: tuple[dict[str, Any], ...]
    usage: Usage


@dataclass(frozen=True)
class _ContextChunk:
    file: str
    start: int
    end: int
    text: str
    symbols: tuple[str, ...]

    def as_record(self) -> dict[str, Any]:
        return {"file": self.file, "start": self.start, "end": self.end, "text": self.text}


class GenerateRunner:
    """Generate grounded answers from saved retrieval context and score citations."""

    name = "generate"

    def run(
        self,
        parent_run_dir: Path,
        *,
        out_dir: Path,
        generator: Callable[[str], str],
        modules: int = 10,
        name: str | None = None,
        baseline: Path | None = None,
    ) -> GenerateResult:
        if modules < 1:
            raise ValueError("modules must be positive")

        parent_dir = Path(parent_run_dir)
        parent_manifest = runio.load_manifest(parent_dir)
        queries_path = runio.resolve_run_artifact(parent_dir, "queries.jsonl")
        ranked_path = runio.resolve_run_artifact(parent_dir, "ranked.jsonl")
        queries = tuple(Query.model_validate(record) for record in _read_jsonl(queries_path))
        if not queries:
            raise ValueError("parent run has no queries")
        ranked = tuple(RankedResult.model_validate(record) for record in _read_jsonl(ranked_path))
        results_by_query = _results_by_query(ranked)
        selected = queries[:modules]

        repo = _repo_payload(parent_manifest, parent_dir)
        provider_name, model_name, dimensions = _generator_provider(generator)
        run_dir = runio.create_run_dir(
            out_dir,
            recipe="generate",
            repository=repo.get("path") or parent_dir,
            name=name,
        )
        manifest = _manifest_base(
            parent_manifest=parent_manifest,
            parent_dir=parent_dir,
            run_dir=run_dir,
            repo=repo,
            provider_name=provider_name,
            model_name=model_name,
            dimensions=dimensions,
            query_count=len(queries),
        )
        runio.write_json(run_dir / "manifest.json", manifest)

        baseline_metrics = _baseline_metrics(baseline)
        evaluator = GenerationEvaluator()
        answers: list[dict[str, Any]] = []
        per_query: dict[str, dict[str, float]] = {}

        try:
            _copy_config(parent_dir, run_dir)
            for query in selected:
                context = _context_chunks(results_by_query.get(query.id, ()), budget=CONTEXT_CHAR_BUDGET)
                prompt = build_prompt(query, context)
                answer = str(generator(prompt))
                expected_citations = (
                    {
                        "file": query.target.file.replace("\\", "/"),
                        "start": query.target.start_line,
                        "end": query.target.end_line,
                    },
                )
                result = evaluator.evaluate(
                    answer,
                    expected_symbols=_expected_symbols(context),
                    expected_citations=expected_citations,
                    cached_context=[chunk.as_record() for chunk in context],
                )
                row = dict(result.metrics)
                per_query[query.id] = row
                answers.append(
                    {
                        "query_id": query.id,
                        "prompt": prompt,
                        "answer": answer,
                        "metrics": dict(row),
                    }
                )

            metrics = {
                metric: stats.mean([row[metric] for row in per_query.values()]) for metric in GENERATION_METRICS
            }
            intervals = {
                metric: stats.bootstrap_ci([row[metric] for row in per_query.values()]) for metric in metrics
            }
            usage = _usage(generator, provider_name, model_name)

            artifacts = _write_artifacts(
                run_dir,
                manifest=manifest,
                answers=answers,
                metrics=metrics,
                intervals=intervals,
                per_query=per_query,
                baseline_metrics=baseline_metrics,
                selected=selected,
            )
            manifest.update(
                {
                    "status": "succeeded",
                    "metrics": metrics,
                    "intervals": {metric: [low, high] for metric, (low, high) in intervals.items()},
                    "baseline": _baseline_payload(baseline_metrics, metrics),
                    "usage": usage.model_dump(mode="json"),
                    "artifacts": artifacts,
                }
            )
            runio.write_json(run_dir / "manifest.json", manifest)
            return GenerateResult(
                child_dir=run_dir,
                manifest=manifest,
                metrics=metrics,
                per_query=per_query,
                answers=tuple(answers),
                usage=usage,
            )
        except Exception as exc:
            manifest.update(
                {
                    "status": "failed",
                    "errors": [{"code": "provider_error", "message": str(exc), "hint": ""}],
                }
            )
            runio.write_json(run_dir / "manifest.json", manifest)
            raise


def build_prompt(query: Query, context: Sequence[_ContextChunk]) -> str:
    """Build the deterministic generation prompt for one query and its context."""
    if context:
        blocks = [
            f"[{index}] {chunk.file}:{chunk.start}-{chunk.end}\n{chunk.text}"
            for index, chunk in enumerate(context, start=1)
        ]
        context_text = "\n\n".join(blocks)
    else:
        context_text = "(no retrieved context)"
    return (
        "You are documenting a code repository.\n"
        "\n"
        "Use only the retrieved context below. Every factual claim must cite its source "
        "with a file:start-line-end reference, for example src/lib.rs:10-24.\n"
        "\n"
        f"Question: {query.text}\n"
        "\n"
        "Retrieved context:\n"
        f"{context_text}\n"
        "\n"
        "Answer with a concise, factual explanation and inline file:start-line-end citations.\n"
    )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                records.append(json.loads(stripped))
    return records


def _results_by_query(ranked: Sequence[RankedResult]) -> dict[str, tuple[RankedResult, ...]]:
    grouped: dict[str, list[RankedResult]] = {}
    for result in ranked:
        grouped.setdefault(result.query_id, []).append(result)
    return {
        query_id: tuple(sorted(values, key=lambda value: value.rank))
        for query_id, values in grouped.items()
    }


def _context_chunks(results: Sequence[RankedResult], *, budget: int) -> tuple[_ContextChunk, ...]:
    """Take ranked chunks in order until the prompt context budget is spent."""
    chunks: list[_ContextChunk] = []
    used = 0
    for result in results:
        chunk = result.chunk
        file = chunk.file.replace("\\", "/")
        header = f"[{len(chunks) + 1}] {file}:{chunk.start_line}-{chunk.end_line}"
        text = chunk.text
        block_size = len(header) + 2 + len(text)
        if used + block_size <= budget:
            chunks.append(
                _ContextChunk(
                    file=file,
                    start=chunk.start_line,
                    end=chunk.end_line,
                    text=text,
                    symbols=_chunk_symbols(chunk.metadata),
                )
            )
            used += block_size
            continue

        remaining = budget - used - len(header) - 2 - len(_TRUNCATION_MARK)
        if remaining > 0:
            chunks.append(
                _ContextChunk(
                    file=file,
                    start=chunk.start_line,
                    end=chunk.end_line,
                    text=text[:remaining] + _TRUNCATION_MARK,
                    symbols=_chunk_symbols(chunk.metadata),
                )
            )
        break
    return tuple(chunks)


def _chunk_symbols(metadata: Mapping[str, Any]) -> tuple[str, ...]:
    raw = metadata.get("symbols")
    if not isinstance(raw, (list, tuple)):
        return ()
    symbols: list[str] = []
    for value in raw:
        if isinstance(value, str) and value:
            symbols.append(value)
    return tuple(symbols)


def _expected_symbols(context: Sequence[_ContextChunk]) -> list[dict[str, str]]:
    seen: set[str] = set()
    symbols: list[dict[str, str]] = []
    for chunk in context:
        for symbol in chunk.symbols:
            if symbol in seen:
                continue
            seen.add(symbol)
            symbols.append({"name": symbol})
    return symbols


def _repo_payload(parent_manifest: Mapping[str, Any], parent_dir: Path) -> dict[str, Any]:
    repo = dict(parent_manifest.get("repo") or {})
    repo.setdefault("path", str(parent_dir))
    repo.setdefault("revision", None)
    repo.setdefault("files", 0)
    return repo


def _manifest_base(
    *,
    parent_manifest: Mapping[str, Any],
    parent_dir: Path,
    run_dir: Path,
    repo: Mapping[str, Any],
    provider_name: str,
    model_name: str,
    dimensions: Any,
    query_count: int,
) -> dict[str, Any]:
    queries = dict(parent_manifest.get("queries") or {})
    queries.setdefault("path", str(parent_dir / "queries.jsonl"))
    queries.setdefault("count", query_count)
    queries.setdefault("digest", "")
    chunking = dict(parent_manifest.get("chunking") or {})
    chunking.setdefault("strategy", "")
    chunking.setdefault("budget", 0)
    chunking.setdefault("unit", "")
    chunking.setdefault("chunks", 0)
    return {
        "schema_version": 1,
        "run_id": run_dir.name,
        "recipe": "generate",
        "created_at": runio.datetime.now(runio.timezone.utc).isoformat(),
        "status": "running",
        "parent_run_id": str(parent_manifest.get("run_id") or parent_dir.name),
        "repo": dict(repo),
        "queries": queries,
        "chunking": chunking,
        "provider": {
            "name": provider_name,
            "model": model_name,
            "dimensions": dimensions,
        },
        "config_digest": _config_digest(parent_manifest, parent_dir),
        "package_version": _package_version(),
        "python_version": _python_version(),
        "usage": Usage().model_dump(mode="json"),
        "metrics": {},
        "intervals": {},
        "baseline": {},
        "artifacts": [],
        "errors": [],
    }


def _config_digest(parent_manifest: Mapping[str, Any], parent_dir: Path) -> str:
    recorded = parent_manifest.get("config_digest")
    if isinstance(recorded, str) and recorded:
        return recorded
    config = parent_dir / "config.toml"
    if config.exists():
        return hashlib.sha256(config.read_bytes()).hexdigest()
    return ""


def _generator_provider(generator: Any) -> tuple[str, str, Any]:
    provider = _first_text(generator, ("provider", "provider_name", "name")) or "injected"
    model = _first_text(generator, ("model", "model_name")) or "injected"
    return provider, model, getattr(generator, "dimensions", None)


def _first_text(value: Any, attributes: Sequence[str]) -> str | None:
    for attribute in attributes:
        candidate = getattr(value, attribute, None)
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def _int_attribute(value: Any, attribute: str) -> int:
    try:
        return max(0, int(getattr(value, attribute, 0) or 0))
    except (TypeError, ValueError):
        return 0


def _usage(generator: Any, provider: str, model: str) -> Usage:
    requests = _int_attribute(generator, "requests")
    input_tokens = _int_attribute(generator, "input_tokens")
    output_tokens = _int_attribute(generator, "output_tokens")
    cost_usd = 0.0
    if (input_tokens or output_tokens) and provider != "injected" and model != "injected":
        try:
            price = cost.get_price(provider, model)
        except cost.UnknownModelError:
            pass
        else:
            cost_usd = (
                requests * price.per_request
                + input_tokens / 1_000_000 * price.input_per_million
                + output_tokens / 1_000_000 * price.output_per_million
            )
    return Usage(
        requests=requests,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )


def _write_artifacts(
    run_dir: Path,
    *,
    manifest: Mapping[str, Any],
    answers: Sequence[Mapping[str, Any]],
    metrics: Mapping[str, float],
    intervals: Mapping[str, tuple[float, float]],
    per_query: Mapping[str, Mapping[str, float]],
    baseline_metrics: Mapping[str, float],
    selected: Sequence[Query],
) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    config = run_dir / "config.toml"
    if config.exists():
        artifacts.append(runio.artifact_ref(run_dir, config))

    runio.write_jsonl(run_dir / "answers.jsonl", answers)
    runio.write_json(
        run_dir / "metrics.json",
        {
            "metrics": dict(metrics),
            "intervals": {name: list(value) for name, value in intervals.items()},
            "baseline": dict(baseline_metrics),
        },
    )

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

    per_query_rows: list[dict[str, Any]] = []
    for query_id, row in per_query.items():
        per_query_rows.append({"query_id": query_id, **row})
    columns = ["query_id"] + list(GENERATION_METRICS)
    runio.write_csv(run_dir / "per_query.csv", per_query_rows, columns)

    runio.write_report(
        run_dir,
        manifest=manifest,
        metrics=metrics,
        intervals=intervals,
        per_query=per_query,
        query_text={query.id: query.text for query in selected},
    )

    for name in ("answers.jsonl", "metrics.json", "metrics.csv", "per_query.csv", "report.html"):
        artifacts.append(runio.artifact_ref(run_dir, run_dir / name))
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


def _copy_config(parent_dir: Path, run_dir: Path) -> None:
    source = parent_dir / "config.toml"
    if source.exists():
        shutil.copyfile(source, run_dir / "config.toml")


def _package_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("deepwiki-bench")
    except PackageNotFoundError:
        return "0.1.0"


def _python_version() -> str:
    import platform

    return platform.python_version()
