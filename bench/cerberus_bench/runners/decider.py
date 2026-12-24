"""Decision runner: score and re-rank a parent run's candidates."""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal, assert_never

from .. import cost, metrics as metric_helpers, runio, stats
from ..inspection import load_run_bundle
from ..models import Query, RankedResult, Usage
from ..providers.live_transports import DecisionProvider, DecisionScore

type ScoringMode = Literal["pointwise", "packed"]

DEFAULT_POINTWISE_PROMPT = (
    "Does this code chunk directly contain or define the target needed to"
    " answer: {query}?"
)
DEFAULT_PACKED_PROMPT = (
    "Does {chunk_id} directly contain or define the target needed to answer:"
    " {query}?"
)
DEFAULT_K_VALUES = (1, 5, 10)


@dataclass(frozen=True)
class DeciderResult:
    child_dir: Path
    manifest: dict[str, Any]
    metrics: dict[str, float]
    intervals: dict[str, tuple[float, float]]
    per_query: dict[str, dict[str, float]]
    usage: Usage
    ranked: tuple[RankedResult, ...]
    decisions: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class _ScoredCandidate:
    cand_idx: int
    pack_idx: int | None
    candidate: RankedResult
    decision: DecisionScore
    row: dict[str, Any]


def _validate_mode(mode: str) -> ScoringMode:
    if mode == "pointwise":
        return "pointwise"
    if mode == "packed":
        return "packed"
    raise ValueError(f"mode must be 'pointwise' or 'packed', got {mode!r}")


def _effective_pack_size(mode: ScoringMode, pack_size: int | None) -> int | None:
    match mode:
        case "pointwise":
            return None
        case "packed":
            return pack_size
        case _:
            assert_never(mode)


def _default_prompt_template(mode: ScoringMode) -> str:
    match mode:
        case "pointwise":
            return DEFAULT_POINTWISE_PROMPT
        case "packed":
            return DEFAULT_PACKED_PROMPT
        case _:
            assert_never(mode)


def prompt_digest(
    mode: str, prompt_template: str, pack_size: int | None
) -> str:
    validated_mode = _validate_mode(mode)
    payload = {
        "mode": validated_mode,
        "prompt_template": prompt_template,
        "pack_size": _effective_pack_size(validated_mode, pack_size),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def partition_packs(
    items: Sequence[RankedResult], pack_size: int
) -> tuple[tuple[RankedResult, ...], ...]:
    """Deterministically slice candidates into contiguous packs of ``pack_size``."""
    if pack_size < 1:
        raise ValueError("pack_size must be positive")
    return tuple(
        tuple(items[start : start + pack_size])
        for start in range(0, len(items), pack_size)
    )


class DeciderRunner:
    name = "decider"

    def run(
        self,
        parent_run_dir: Path,
        *,
        out_dir: Path,
        provider: str = "perplexity",
        model: str = "pplx-decider-v1.3",
        mode: ScoringMode = "pointwise",
        top_k: int = 100,
        pack_size: int = 25,
        min_score: float | None = None,
        k_values: Sequence[int] = DEFAULT_K_VALUES,
        prompt_template: str | None = None,
        base_url: str | None = None,
        decider: DecisionProvider | None = None,
        name: str | None = None,
        baseline: Path | None = None,
    ) -> DeciderResult:
        if decider is None:
            raise ValueError("decider requires an injected DecisionProvider")
        validated_mode = _validate_mode(mode)
        if top_k < 1:
            raise ValueError("top_k must be positive")
        match validated_mode:
            case "pointwise":
                effective_pack_size = None
            case "packed":
                if pack_size < 1:
                    raise ValueError("pack_size must be positive for packed mode")
                effective_pack_size = pack_size
            case _:
                assert_never(validated_mode)
        if min_score is not None and not (0.0 <= min_score <= 1.0):
            raise ValueError("min_score must be in [0.0, 1.0]")
        selected_k = tuple(k_values)
        if not selected_k or any(k < 1 for k in selected_k):
            raise ValueError("k values must be positive")
        selected_k = tuple(sorted(set(selected_k)))

        resolved_base = base_url or getattr(decider, "base_url", None)
        template = prompt_template or _default_prompt_template(validated_mode)
        p_digest = prompt_digest(
            validated_mode, template, effective_pack_size
        )

        parent_dir = Path(parent_run_dir)
        bundle = load_run_bundle(parent_dir)
        if not bundle.queries:
            raise ValueError("parent run has no queries")
        if not any(bundle.ranked_by_query.values()):
            raise ValueError("parent run has no ranked results")

        parent_id = str(bundle.manifest.get("run_id") or parent_dir.name)
        repository = str(bundle.manifest.get("repo", {}).get("path", ""))
        child_dir = runio.create_run_dir(
            out_dir, recipe="decider", repository=repository, name=name
        )

        config_digest = hashlib.sha256(
            json.dumps(
                {
                    "provider": provider,
                    "model": model,
                    "base_url": resolved_base,
                    "mode": validated_mode,
                    "top_k": top_k,
                    "pack_size": effective_pack_size,
                    "min_score": min_score,
                    "k_values": list(selected_k),
                    "prompt_digest": p_digest,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        manifest: dict[str, Any] = {
            "schema_version": 1,
            "run_id": child_dir.name,
            "recipe": "decider",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "running",
            "parent_run_id": parent_id,
            "repo": dict(bundle.manifest.get("repo") or {}),
            "queries": dict(bundle.manifest.get("queries") or {}),
            "chunking": dict(bundle.manifest.get("chunking") or {}),
            "provider": {
                "name": provider,
                "model": model,
                "base_url": resolved_base,
                "dimensions": None,
            },
            "decider": {
                "mode": validated_mode,
                "top_k": top_k,
                "pack_size": effective_pack_size,
                "min_score": min_score,
                "prompt_template": template,
                "prompt_digest": p_digest,
            },
            "config_digest": config_digest,
            "package_version": _package_version(),
            "python_version": platform.python_version(),
            "usage": Usage().model_dump(mode="json"),
            "metrics": {},
            "intervals": {},
            "baseline": {},
            "artifacts": [],
            "errors": [],
        }
        runio.write_json(child_dir / "manifest.json", manifest)

        decisions_out: list[dict[str, Any]] = []
        try:
            ranked = _score_queries(
                bundle.queries,
                bundle.ranked_by_query,
                decider=decider,
                mode=validated_mode,
                top_k=top_k,
                pack_size=pack_size,
                min_score=min_score,
                prompt_template=template,
                p_digest=p_digest,
                decisions_out=decisions_out,
            )
            metric_result = metric_helpers.evaluate_ranked_results_with_first_line(
                # pyrefly: ignore[bad-argument-type]
                bundle.queries, ranked, k_values=selected_k
            )
            metrics = metric_result.metrics
            per_query = metric_result.per_query
            intervals = {
                metric: stats.bootstrap_ci(
                    [row[metric] for row in per_query.values()]
                )
                for metric in metrics
            }
            baseline_metrics = _baseline_metrics(baseline)
            usage = _usage(
                decider, provider, model, validated_mode, decisions_out
            )

            manifest.update(
                {
                    "status": "succeeded",
                    "usage": usage.model_dump(mode="json"),
                    "metrics": metrics,
                    "intervals": {
                        key: [low, high] for key, (low, high) in intervals.items()
                    },
                    "baseline": {
                        "metrics": baseline_metrics,
                        "deltas": {
                            key: float(metrics[key] - baseline_metrics[key])
                            for key in metrics
                            if key in baseline_metrics
                        },
                    },
                }
            )
            artifacts = _write_artifacts(
                child_dir,
                parent_dir=parent_dir,
                manifest=manifest,
                queries=bundle.queries,
                ranked=ranked,
                decisions=decisions_out,
                metrics=metrics,
                intervals=intervals,
                per_query=per_query,
                baseline_metrics=baseline_metrics,
            )
            manifest["artifacts"] = artifacts
            runio.write_json(child_dir / "manifest.json", manifest)
            return DeciderResult(
                child_dir=child_dir,
                manifest=manifest,
                metrics=metrics,
                intervals=intervals,
                per_query=per_query,
                usage=usage,
                ranked=ranked,
                decisions=tuple(decisions_out),
            )
        except Exception as exc:
            partial_usage = _usage(
                decider, provider, model, validated_mode, decisions_out
            )
            manifest.update(
                {
                    "status": "failed",
                    "usage": partial_usage.model_dump(mode="json"),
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


def _record_decision(
    scored: list[_ScoredCandidate],
    decisions_out: list[dict[str, Any]],
    *,
    query_id: str,
    cand_idx: int,
    pack_idx: int | None,
    candidate: RankedResult,
    score: DecisionScore,
) -> None:
    row: dict[str, Any] = {
        "query_id": query_id,
        "candidate_index": cand_idx,
        "pack_index": pack_idx,
        "tokens": score.tokens,
    }
    decisions_out.append(row)
    scored.append(
        _ScoredCandidate(
            cand_idx=cand_idx,
            pack_idx=pack_idx,
            candidate=candidate,
            decision=score,
            row=row,
        )
    )


def _score_sort_key(item: _ScoredCandidate) -> tuple[float, int]:
    return (-item.decision.score, item.candidate.rank)


def _score_queries(
    queries: Sequence[Query],
    ranked_by_query: Mapping[str, Sequence[RankedResult]],
    *,
    decider: DecisionProvider,
    mode: ScoringMode,
    top_k: int,
    pack_size: int,
    min_score: float | None,
    prompt_template: str,
    p_digest: str,
    decisions_out: list[dict[str, Any]],
) -> tuple[RankedResult, ...]:
    all_ranked: list[RankedResult] = []

    for query in queries:
        candidates = tuple(ranked_by_query.get(query.id, ())[:top_k])
        if not candidates:
            continue

        scored: list[_ScoredCandidate] = []

        match mode:
            case "pointwise":
                raw_scores = list(
                    decider.decide_pointwise(
                        query.text,
                        [candidate.chunk.text for candidate in candidates],
                        prompt_template=prompt_template,
                    )
                )
                if len(raw_scores) != len(candidates):
                    raise ValueError(
                        f"decider returned {len(raw_scores)} scores for"
                        f" {len(candidates)} candidates (query {query.id!r})"
                    )
                for index, (candidate, score) in enumerate(
                    zip(candidates, raw_scores)
                ):
                    _record_decision(
                        scored,
                        decisions_out,
                        query_id=query.id,
                        cand_idx=index,
                        pack_idx=None,
                        candidate=candidate,
                        score=score,
                    )
            case "packed":
                packs = partition_packs(candidates, pack_size)
                flat_index = 0
                for pack_index, pack in enumerate(packs):
                    raw_groups = list(
                        decider.decide_packed(
                            query.text,
                            [[candidate.chunk.text for candidate in pack]],
                            prompt_template=prompt_template,
                        )
                    )
                    if len(raw_groups) != 1:
                        raise ValueError(
                            f"decider returned {len(raw_groups)} groups for 1 pack"
                            f" (query {query.id!r}, pack {pack_index})"
                        )
                    scores = list(raw_groups[0])
                    if len(scores) != len(pack):
                        raise ValueError(
                            f"decider pack {pack_index} returned {len(scores)} scores"
                            f" for {len(pack)} candidates (query {query.id!r})"
                        )
                    for candidate, score in zip(pack, scores):
                        _record_decision(
                            scored,
                            decisions_out,
                            query_id=query.id,
                            cand_idx=flat_index,
                            pack_idx=pack_index,
                            candidate=candidate,
                            score=score,
                        )
                        flat_index += 1
            case _:
                assert_never(mode)

        reordered = sorted(scored, key=_score_sort_key)
        next_rank = 1
        for item in reordered:
            score_value = float(item.decision.score)
            kept = min_score is None or score_value >= min_score
            assigned_rank: int | None = None
            if kept:
                assigned_rank = next_rank
                next_rank += 1
                all_ranked.append(
                    RankedResult(
                        query_id=query.id,
                        chunk=item.candidate.chunk,
                        score=score_value,
                        rank=assigned_rank,
                        backend=f"decider-{mode}",
                    )
                )
            item.row.update(
                {
                    "file": item.candidate.chunk.file.replace("\\", "/"),
                    "start_line": item.candidate.chunk.start_line,
                    "end_line": item.candidate.chunk.end_line,
                    "chunk_sha256": hashlib.sha256(
                        item.candidate.chunk.text.encode("utf-8")
                    ).hexdigest(),
                    "original_rank": item.candidate.rank,
                    "new_rank": assigned_rank,
                    "kept": kept,
                    "score": score_value,
                    "prompt_digest": p_digest,
                }
            )

    return tuple(all_ranked)


def _usage(
    decider: Any,
    provider: str,
    model: str,
    mode: ScoringMode,
    decisions: Sequence[dict[str, Any]],
) -> Usage:
    requests = int(getattr(decider, "requests", 0) or 0)
    if requests <= 0 and decisions:
        match mode:
            case "packed":
                requests = len(
                    {
                        (row["query_id"], row["pack_index"])
                        for row in decisions
                    }
                )
            case "pointwise":
                requests = len(decisions)
            case _:
                assert_never(mode)

    input_tokens = int(getattr(decider, "input_tokens", 0) or 0)
    if input_tokens <= 0 and decisions:
        input_tokens = sum(int(row.get("tokens", 0)) for row in decisions)

    try:
        price = cost.get_price(provider, model)
        cost_usd = (
            input_tokens / 1_000_000 * price.input_per_million
            + requests * price.per_request
        )
    except cost.UnknownModelError:
        cost_usd = 0.0
    return Usage(requests=requests, input_tokens=input_tokens, cost_usd=cost_usd)


def _write_artifacts(
    child_dir: Path,
    *,
    parent_dir: Path,
    manifest: dict[str, Any],
    queries: Sequence[Query],
    ranked: Sequence[RankedResult],
    decisions: Sequence[dict[str, Any]],
    metrics: Mapping[str, float],
    intervals: Mapping[str, Sequence[float]],
    per_query: Mapping[str, Mapping[str, float]],
    baseline_metrics: Mapping[str, float],
) -> list[dict[str, Any]]:
    written: list[str] = []
    parent_config = parent_dir / "config.toml"
    if parent_config.exists():
        shutil.copyfile(parent_config, child_dir / "config.toml")
        written.append("config.toml")

    runio.write_jsonl(
        child_dir / "ranked.jsonl",
        (result.model_dump(mode="json") for result in ranked),
    )
    written.append("ranked.jsonl")
    runio.write_jsonl(child_dir / "decisions.jsonl", decisions)
    written.append("decisions.jsonl")

    metric_rows = [
        {
            "metric": name,
            "value": metrics[name],
            "ci_low": intervals[name][0],
            "ci_high": intervals[name][1],
            "baseline": baseline_metrics.get(name, ""),
        }
        for name in sorted(metrics)
    ]
    runio.write_csv(
        child_dir / "metrics.csv",
        metric_rows,
        ["metric", "value", "ci_low", "ci_high", "baseline"],
    )
    written.append("metrics.csv")
    runio.write_json(
        child_dir / "metrics.json",
        {
            "metrics": dict(metrics),
            "intervals": {key: list(value) for key, value in intervals.items()},
            "baseline": dict(baseline_metrics),
        },
    )
    written.append("metrics.json")

    per_query_rows = [
        {"query_id": query_id, **per_query[query_id]}
        for query_id in sorted(per_query)
    ]
    columns = ["query_id"] + sorted(
        {key for row in per_query_rows for key in row if key != "query_id"}
    )
    runio.write_csv(child_dir / "per_query.csv", per_query_rows, columns)
    written.append("per_query.csv")

    pre_report = [
        runio.artifact_ref(child_dir, child_dir / name) for name in written
    ]
    manifest["artifacts"] = pre_report
    runio.write_report(
        child_dir,
        manifest=manifest,
        metrics=metrics,
        intervals=intervals,
        per_query=per_query,
        query_text={query.id: query.text for query in queries},
    )
    return [
        *pre_report,
        runio.artifact_ref(child_dir, child_dir / "report.html"),
    ]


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
    try:
        return version("cerberus-bench")
    except PackageNotFoundError:
        return "0.1.0"
