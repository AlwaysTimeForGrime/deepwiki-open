"""Purity runner: score ranked chunks without any provider call."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import runio, stats
from ..evaluators.purity import PurityEvaluator
from ..models import Query, RankedResult, Usage

DEFAULT_K_VALUES = (1, 5, 10)


@dataclass(frozen=True)
class PurityResult:
    child_dir: Path
    manifest: dict[str, Any]
    metrics: dict[str, float]
    intervals: dict[str, tuple[float, float]]
    per_query: dict[str, dict[str, float]]
    usage: Usage
    queries: tuple[Query, ...]


class PurityRunner:
    name = "purity"

    def run(
        self,
        parent_run_dir: Path,
        *,
        out_dir: Path,
        k_values: Sequence[int] = DEFAULT_K_VALUES,
        tokenizer: str = "tiktoken",
        name: str | None = None,
        baseline: Path | None = None,
    ) -> PurityResult:
        selected = tuple(k_values)
        if not selected or any(k < 1 for k in selected):
            raise ValueError("k values must be positive")
        if tokenizer not in {"tiktoken", "whitespace"}:
            raise ValueError("tokenizer must be 'tiktoken' or 'whitespace'")

        parent_dir = Path(parent_run_dir)
        parent_manifest = runio.load_manifest(parent_dir)
        queries_path = runio.resolve_run_artifact(parent_dir, "queries.jsonl")
        ranked_path = runio.resolve_run_artifact(parent_dir, "ranked.jsonl")
        queries = _load_queries(queries_path)
        ranked = _load_ranked(ranked_path)
        token_fn = _tokenizer(tokenizer)

        # pyrefly: ignore[bad-argument-type]
        result, _ = PurityEvaluator(k_values=selected, tokenizer=token_fn).evaluate(
            queries, ranked
        )
        intervals = {
            metric: stats.bootstrap_ci([row[metric] for row in result.per_query.values()])
            for metric in result.metrics
        }
        baseline_metrics = _baseline_metrics(baseline)

        child_dir = runio.create_run_dir(
            out_dir,
            recipe="purity",
            repository=str(parent_manifest.get("repo", {}).get("path", "")),
            name=name,
        )
        manifest = _manifest_base(parent_dir, child_dir, parent_manifest)
        runio.write_json(child_dir / "manifest.json", manifest)

        try:
            metric_rows = [
                {
                    "metric": key,
                    "value": value,
                    "ci_low": intervals[key][0],
                    "ci_high": intervals[key][1],
                    "baseline": baseline_metrics.get(key, ""),
                }
                for key, value in sorted(result.metrics.items())
            ]
            runio.write_csv(
                child_dir / "metrics.csv",
                metric_rows,
                ["metric", "value", "ci_low", "ci_high", "baseline"],
            )
            runio.write_json(
                child_dir / "metrics.json",
                {
                    "metrics": result.metrics,
                    "intervals": {key: list(value) for key, value in intervals.items()},
                    "baseline": baseline_metrics,
                },
            )
            per_query_rows = [
                {"query_id": query_id, **result.per_query[query_id]}
                for query_id in sorted(result.per_query)
            ]
            columns = ["query_id"] + sorted(
                {key for row in per_query_rows for key in row if key != "query_id"}
            )
            runio.write_csv(child_dir / "per_query.csv", per_query_rows, columns)

            copied: list[str] = []
            config_source = parent_dir / "config.toml"
            if config_source.exists():
                shutil.copyfile(config_source, child_dir / "config.toml")
                copied.append("config.toml")
            for fname in ("queries.jsonl", "chunks.jsonl", "ranked.jsonl"):
                source = runio.resolve_run_artifact(parent_dir, fname)
                shutil.copyfile(source, child_dir / fname)
                copied.append(fname)

            manifest.update(
                {
                    "status": "succeeded",
                    "usage": Usage().model_dump(mode="json"),
                    "metrics": result.metrics,
                    "intervals": {
                        key: list(value) for key, value in intervals.items()
                    },
                    "baseline": {
                        "metrics": baseline_metrics,
                        "deltas": {
                            key: float(result.metrics[key] - baseline_metrics[key])
                            for key in result.metrics
                            if key in baseline_metrics
                        },
                    },
                }
            )
            pre_report = [
                runio.artifact_ref(child_dir, child_dir / fname)
                for fname in ("metrics.json", "metrics.csv", "per_query.csv", *copied)
            ]
            manifest["artifacts"] = pre_report
            runio.write_report(
                child_dir,
                manifest=manifest,
                metrics=result.metrics,
                intervals=intervals,
                per_query=result.per_query,
                query_text={query.id: query.text for query in queries},
            )
            manifest["artifacts"] = [
                *pre_report,
                runio.artifact_ref(child_dir, child_dir / "report.html"),
            ]
            runio.write_json(child_dir / "manifest.json", manifest)
            return PurityResult(
                child_dir=child_dir,
                manifest=manifest,
                metrics=dict(result.metrics),
                intervals=intervals,
                per_query={key: dict(value) for key, value in result.per_query.items()},
                usage=Usage(),
                queries=queries,
            )
        except Exception as exc:
            manifest.update(
                {
                    "status": "failed",
                    "errors": [
                        {
                            "code": (
                                "validation_error"
                                if isinstance(exc, ValueError)
                                else "provider_error"
                            ),
                            "message": str(exc),
                            "hint": "",
                        }
                    ],
                }
            )
            runio.write_json(child_dir / "manifest.json", manifest)
            raise


def _load_queries(path: Path) -> tuple[Query, ...]:
    queries: list[Query] = []
    seen: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            query = Query.model_validate(json.loads(line))
        except ValueError as exc:
            raise ValueError(f"invalid query at {path}:{number}: {exc}") from exc
        if query.id in seen:
            raise ValueError(f"duplicate query id in parent: {query.id}")
        seen.add(query.id)
        queries.append(query)
    if not queries:
        raise ValueError("parent run has no queries")
    return tuple(queries)


def _load_ranked(path: Path) -> dict[str, list[RankedResult]]:
    grouped: dict[str, list[RankedResult]] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            result = RankedResult.model_validate(json.loads(line))
        except ValueError as exc:
            raise ValueError(f"invalid ranked result at {path}:{number}: {exc}") from exc
        grouped.setdefault(result.query_id, []).append(result)
    if not grouped:
        raise ValueError("parent run has no ranked results")
    for results in grouped.values():
        results.sort(key=lambda result: result.rank)
    return grouped


def _tokenizer(name: str):
    if name == "whitespace":
        # pyrefly: ignore[implicit-any-lambda]
        return lambda text: text.split()
    import tiktoken

    encoder = tiktoken.get_encoding("cl100k_base")
    return encoder.encode


def _manifest_base(
    parent_dir: Path,
    child_dir: Path,
    parent: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "run_id": child_dir.name,
        "recipe": "purity",
        "created_at": runio.datetime.now(runio.timezone.utc).isoformat(),
        "status": "running",
        "parent_run_id": parent.get("run_id") or parent_dir.name,
        "repo": dict(parent.get("repo") or {}),
        "queries": dict(parent.get("queries") or {}),
        "chunking": dict(parent.get("chunking") or {}),
        "provider": dict(parent.get("provider") or {}),
        "config_digest": parent.get("config_digest"),
        "package_version": parent.get("package_version") or _package_version(),
        "python_version": parent.get("python_version") or _python_version(),
        "usage": Usage().model_dump(mode="json"),
        "metrics": {},
        "intervals": {},
        "baseline": {},
        "artifacts": [],
        "errors": [],
    }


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
    return {
        str(key): float(value)
        for key, value in raw.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }


def _package_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("cerberus-bench")
    except PackageNotFoundError:
        return "0.1.0"


def _python_version() -> str:
    import platform

    return platform.python_version()
