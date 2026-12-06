"""Export aggregate metrics from canonical benchmark runs to Langfuse."""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from .results_models import RunRecord

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export aggregate metrics from a benchmark run.json to Langfuse."
    )
    parser.add_argument("run_json", type=Path, help="Canonical published run.json")
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Allow sending the allowlisted run metadata and metrics off this machine.",
    )
    return parser


def _configure_langfuse_environment(*, allow_remote: bool) -> None:
    urls = [
        value
        for value in (os.environ.get("LANGFUSE_BASE_URL"), os.environ.get("LANGFUSE_HOST"))
        if value
    ]
    if not urls:
        urls = ["http://localhost:3000"]
        os.environ["LANGFUSE_BASE_URL"] = urls[0]

    local = all(urlsplit(url).hostname in _LOCAL_HOSTS for url in urls)
    if not local and not allow_remote:
        raise ValueError("Non-loopback Langfuse endpoint requires --allow-remote.")
    if local:
        os.environ.setdefault("LANGFUSE_PUBLIC_KEY", "pk-lf-local")
        os.environ.setdefault("LANGFUSE_SECRET_KEY", "sk-lf-local")


def _metric_values(run: RunRecord) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for node in run.nodes:
        for metric_name, value in node.metrics.items():
            name = f"{node.node_id}.{metric_name}"
            if name in metrics:
                raise ValueError(f"Duplicate metric identity {name}.")
            metric_value = float(value)
            if not math.isfinite(metric_value):
                raise ValueError(f"Non-finite metric value for {name}.")
            metrics[name] = metric_value
    return dict(sorted(metrics.items()))


def _export_data(
    run: RunRecord,
) -> tuple[str, str, dict[str, Any], list[dict[str, Any]]]:
    trace_id = uuid5(NAMESPACE_URL, f"deepwiki-bench:trace:{run.run_id}").hex
    session_id = f"bench:{run.campaign}:{run.experiment}"
    metadata: dict[str, Any] = {
        "run_id": run.run_id,
        "campaign": run.campaign,
        "experiment": run.experiment,
        "variant": run.variant,
        "benchmark_revision": run.code.bench_revision,
        "input_files": run.input.files,
        "input_queries": run.input.queries,
    }
    recipe_name = run.recipe.get("name")
    if isinstance(recipe_name, str):
        metadata["recipe"] = recipe_name

    scores = [
        {
            "score_id": uuid5(
                NAMESPACE_URL,
                f"deepwiki-bench:score:{run.run_id}:{name}",
            ).hex,
            "name": name,
            "value": value,
        }
        for name, value in _metric_values(run).items()
    ]
    return trace_id, session_id, metadata, scores


def export_run(run: RunRecord, langfuse: Any) -> tuple[str, int]:
    from langfuse import propagate_attributes

    trace_id, session_id, metadata, scores = _export_data(run)
    with (
        propagate_attributes(session_id=session_id),
        langfuse.start_as_current_observation(
            trace_context={"trace_id": trace_id},
            as_type="span",
            name="deepwiki-benchmark-run",
            input={"kind": "aggregate-benchmark-result"},
            metadata=metadata,
        ) as observation,
    ):
        observation.update(output={"metric_count": len(scores)})

    for score in scores:
        langfuse.create_score(
            score_id=score["score_id"],
            trace_id=trace_id,
            name=score["name"],
            value=score["value"],
            data_type="NUMERIC",
            metadata={"benchmark_run_id": run.run_id, "variant": run.variant},
        )
    langfuse.flush()
    return trace_id, len(scores)


def _comparison_data(
    baseline: RunRecord, candidate: RunRecord
) -> tuple[
    str,
    str,
    dict[str, Any],
    list[dict[str, Any]],
    dict[str, dict[str, float]],
]:
    if baseline.repo.name != candidate.repo.name:
        raise ValueError("Runs must belong to the same repository.")
    if (
        baseline.campaign != candidate.campaign
        or baseline.experiment != candidate.experiment
    ):
        raise ValueError("Runs must belong to the same campaign and experiment.")
    if baseline.run_id == candidate.run_id:
        raise ValueError("Baseline and candidate must have different run IDs.")

    baseline_metrics = _metric_values(baseline)
    candidate_metrics = _metric_values(candidate)
    if baseline_metrics.keys() != candidate_metrics.keys():
        baseline_only = sorted(baseline_metrics.keys() - candidate_metrics.keys())
        candidate_only = sorted(candidate_metrics.keys() - baseline_metrics.keys())
        raise ValueError(
            f"Metric sets differ; baseline-only: {baseline_only}; "
            f"candidate-only: {candidate_only}."
        )

    trace_id = uuid5(
        NAMESPACE_URL,
        f"deepwiki-bench:comparison:{baseline.run_id}:{candidate.run_id}",
    ).hex
    session_id = f"bench:{baseline.campaign}:{baseline.experiment}"
    metadata: dict[str, Any] = {
        "campaign": baseline.campaign,
        "experiment": baseline.experiment,
        "baseline_run_id": baseline.run_id,
        "candidate_run_id": candidate.run_id,
        "baseline_variant": baseline.variant,
        "candidate_variant": candidate.variant,
        "metric_count": len(baseline_metrics),
    }
    comparison: dict[str, dict[str, float]] = {}
    for name, baseline_value in baseline_metrics.items():
        candidate_value = candidate_metrics[name]
        delta = candidate_value - baseline_value
        if not math.isfinite(delta):
            raise ValueError(f"Non-finite metric delta for {name}.")
        comparison[name] = {
            "baseline": baseline_value,
            "candidate": candidate_value,
            "delta": delta,
        }
    scores = [
        {
            "score_id": uuid5(
                NAMESPACE_URL,
                f"deepwiki-bench:delta:{baseline.run_id}:{candidate.run_id}:{name}",
            ).hex,
            "name": f"delta.{name}",
            "value": values["delta"],
        }
        for name, values in comparison.items()
    ]
    return trace_id, session_id, metadata, scores, comparison


def export_comparison(
    baseline: RunRecord, candidate: RunRecord, langfuse: Any
) -> tuple[str, int]:
    from langfuse import propagate_attributes

    trace_id, session_id, metadata, scores, comparison = _comparison_data(
        baseline, candidate
    )
    with (
        propagate_attributes(session_id=session_id),
        langfuse.start_as_current_observation(
            trace_context={"trace_id": trace_id},
            as_type="span",
            name="deepwiki-benchmark-comparison",
            input={"kind": "aggregate-benchmark-comparison"},
            metadata=metadata,
        ) as observation,
    ):
        observation.update(
            output={
                "delta_definition": "candidate - baseline",
                "metrics": comparison,
            }
        )

    for score in scores:
        langfuse.create_score(
            score_id=score["score_id"],
            trace_id=trace_id,
            name=score["name"],
            value=score["value"],
            data_type="NUMERIC",
            metadata={
                "baseline_run_id": baseline.run_id,
                "candidate_run_id": candidate.run_id,
                "baseline_variant": baseline.variant,
                "candidate_variant": candidate.variant,
            },
        )
    langfuse.flush()
    return trace_id, len(scores)


def _stability_summary(
    runs: Sequence[RunRecord],
) -> tuple[dict[str, Any], dict[str, dict[str, float]]]:
    if len(runs) < 2:
        raise ValueError("At least two runs are required for a stability summary.")

    first = runs[0]
    if len({run.run_id for run in runs}) != len(runs):
        raise ValueError("Runs must have distinct run IDs.")
    if any(run.repo.name != first.repo.name for run in runs[1:]):
        raise ValueError("Runs must belong to the same repository.")
    if any(
        run.campaign != first.campaign or run.experiment != first.experiment
        for run in runs[1:]
    ):
        raise ValueError("Runs must belong to the same campaign and experiment.")
    if any(run.variant != first.variant for run in runs[1:]):
        raise ValueError("Runs must belong to the same variant.")

    metrics_by_run = [_metric_values(run) for run in runs]
    metric_names = metrics_by_run[0].keys()
    if any(metrics.keys() != metric_names for metrics in metrics_by_run[1:]):
        raise ValueError("Metric sets differ across replicate runs.")

    run_ids = sorted(run.run_id for run in runs)
    metadata: dict[str, Any] = {
        "campaign": first.campaign,
        "experiment": first.experiment,
        "variant": first.variant,
        "run_ids": run_ids,
        "replicate_count": len(runs),
        "metric_count": len(metric_names),
    }
    summary: dict[str, dict[str, float]] = {}
    for name in metric_names:
        values = [metrics[name] for metrics in metrics_by_run]
        median = float(statistics.median(values))
        deviations = [abs(value - median) for value in values]
        mad = float(statistics.median(deviations))
        spread = float(max(values) - min(values))
        if not all(math.isfinite(value) for value in (median, mad, spread)):
            raise ValueError(f"Non-finite stability summary for {name}.")
        summary[name] = {"median": median, "mad": mad, "range": spread}
    return metadata, summary


def _stability_data(
    runs: Sequence[RunRecord],
) -> tuple[str, str, dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    metadata, summary = _stability_summary(runs)
    run_ids = metadata["run_ids"]
    identity = json.dumps(run_ids, separators=(",", ":"))
    trace_id = uuid5(NAMESPACE_URL, f"deepwiki-bench:stability:{identity}").hex
    session_id = f"bench:{metadata['campaign']}:{metadata['experiment']}"

    scores: list[dict[str, Any]] = []
    for name, values in summary.items():
        for statistic, value in values.items():
            scores.append(
                {
                    "score_id": uuid5(
                        NAMESPACE_URL,
                        f"deepwiki-bench:stability-score:{identity}:{statistic}:{name}",
                    ).hex,
                    "name": f"stability.{statistic}.{name}",
                    "value": value,
                    "statistic": statistic,
                }
            )
    return trace_id, session_id, metadata, scores, summary


def export_stability(runs: Sequence[RunRecord], langfuse: Any) -> tuple[str, int]:
    return _export_stability_data(_stability_data(runs), langfuse)


def _export_stability_data(
    stability_data: tuple[
        str, str, dict[str, Any], list[dict[str, Any]], dict[str, Any]
    ],
    langfuse: Any,
) -> tuple[str, int]:
    from langfuse import propagate_attributes

    trace_id, session_id, metadata, scores, summary = stability_data
    run_ids = metadata["run_ids"]
    with (
        propagate_attributes(session_id=session_id),
        langfuse.start_as_current_observation(
            trace_context={"trace_id": trace_id},
            as_type="span",
            name="deepwiki-benchmark-stability",
            input={"kind": "aggregate-benchmark-repeatability"},
            metadata=metadata,
        ) as observation,
    ):
        observation.update(
            output={
                "definitions": {
                    "median": "median of replicate values",
                    "mad": "median absolute deviation from the median",
                    "range": "maximum minus minimum",
                },
                "metrics": summary,
            }
        )

    for score in scores:
        langfuse.create_score(
            score_id=score["score_id"],
            trace_id=trace_id,
            name=score["name"],
            value=score["value"],
            data_type="NUMERIC",
            metadata={
                "variant": metadata["variant"],
                "replicate_count": metadata["replicate_count"],
                "run_ids": run_ids,
                "summary_statistic": score["statistic"],
            },
        )
    langfuse.flush()
    return trace_id, len(scores)


def stability_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Summarize repeated benchmark-run variability in Langfuse."
    )
    parser.add_argument(
        "run_json",
        nargs="+",
        type=Path,
        help="Two or more canonical replicate run.json files",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Allow sending the allowlisted stability summary off this machine.",
    )
    args = parser.parse_args(argv)
    try:
        runs = [
            RunRecord.model_validate_json(path.read_text(encoding="utf-8"))
            for path in args.run_json
        ]
        stability_data = _stability_data(runs)
        _configure_langfuse_environment(allow_remote=args.allow_remote)
        from langfuse import get_client

        trace_id, score_count = _export_stability_data(
            stability_data, get_client()
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(
        f"Summarized {len(runs)} replicate runs: "
        f"{score_count} scores; trace {trace_id}"
    )
    return 0


def _validated_metric_directions(
    requested: Mapping[str, str] | None, metric_names: set[str]
) -> dict[str, str]:
    directions = dict(requested or {})
    invalid = {value for value in directions.values()} - {"maximize", "minimize"}
    if invalid:
        raise ValueError(
            f"Metric directions must be 'maximize' or 'minimize'; got {sorted(invalid)}."
        )
    unknown = directions.keys() - metric_names
    if unknown:
        raise ValueError(f"Unknown metric direction targets: {sorted(unknown)}.")
    return dict(sorted(directions.items()))


def _collect_metric_directions(
    maximize: Sequence[str], minimize: Sequence[str]
) -> dict[str, str]:
    directions: dict[str, str] = {}
    for direction, metric_names in (
        ("maximize", maximize),
        ("minimize", minimize),
    ):
        for metric_name in metric_names:
            if metric_name in directions:
                raise ValueError(
                    f"Metric direction declared more than once: {metric_name}."
                )
            directions[metric_name] = direction
    return directions


def _question_set_status(runs: Sequence[RunRecord]) -> str:
    digests = {
        run.input.questions_digest
        for run in runs
        if run.input.questions_digest
    }
    if len(digests) > 1:
        return "mismatch"
    if len(digests) == 1 and all(run.input.questions_digest for run in runs):
        return "matched"
    return "unverified"


def _replicate_comparison_data(
    baseline_runs: Sequence[RunRecord],
    candidate_runs: Sequence[RunRecord],
    metric_directions: Mapping[str, str] | None = None,
    require_matched_questions: bool = False,
) -> tuple[str, str, dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    baseline_ids = {run.run_id for run in baseline_runs}
    candidate_ids = {run.run_id for run in candidate_runs}
    if baseline_ids & candidate_ids:
        raise ValueError("Run IDs must be unique across both cohorts.")

    baseline_metadata, baseline_summary = _stability_summary(baseline_runs)
    candidate_metadata, candidate_summary = _stability_summary(candidate_runs)
    if baseline_runs[0].repo.name != candidate_runs[0].repo.name:
        raise ValueError("Cohorts must belong to the same repository.")
    if (
        baseline_metadata["campaign"] != candidate_metadata["campaign"]
        or baseline_metadata["experiment"] != candidate_metadata["experiment"]
    ):
        raise ValueError("Cohorts must belong to the same campaign and experiment.")
    if baseline_metadata["variant"] == candidate_metadata["variant"]:
        raise ValueError("Baseline and candidate cohorts must use different variants.")
    if baseline_summary.keys() != candidate_summary.keys():
        raise ValueError("Metric sets differ between baseline and candidate cohorts.")
    metric_directions = _validated_metric_directions(
        metric_directions, set(baseline_summary)
    )
    question_set_status = _question_set_status(
        [*baseline_runs, *candidate_runs]
    )
    if require_matched_questions and question_set_status != "matched":
        raise ValueError(
            "Question-set fingerprints are not fully matched across cohorts."
        )

    baseline_run_ids = baseline_metadata["run_ids"]
    candidate_run_ids = candidate_metadata["run_ids"]
    identity_parts: list[Any] = [baseline_run_ids, candidate_run_ids]
    if metric_directions:
        identity_parts.append(metric_directions)
    identity = json.dumps(identity_parts, separators=(",", ":"))
    trace_id = uuid5(
        NAMESPACE_URL, f"deepwiki-bench:replicate-comparison:{identity}"
    ).hex
    session_id = (
        f"bench:{baseline_metadata['campaign']}:{baseline_metadata['experiment']}"
    )
    metadata: dict[str, Any] = {
        "campaign": baseline_metadata["campaign"],
        "experiment": baseline_metadata["experiment"],
        "baseline_variant": baseline_metadata["variant"],
        "candidate_variant": candidate_metadata["variant"],
        "baseline_run_ids": baseline_run_ids,
        "candidate_run_ids": candidate_run_ids,
        "baseline_replicate_count": len(baseline_run_ids),
        "candidate_replicate_count": len(candidate_run_ids),
        "metric_count": len(baseline_summary),
        "question_set_status": question_set_status,
    }
    if metric_directions:
        metadata["metric_directions"] = metric_directions

    comparison: dict[str, dict[str, float]] = {}
    scores: list[dict[str, Any]] = []
    for metric_name, baseline in baseline_summary.items():
        candidate = candidate_summary[metric_name]
        median_delta = candidate["median"] - baseline["median"]
        if not math.isfinite(median_delta):
            raise ValueError(f"Non-finite median delta for {metric_name}.")
        values = {
            "delta.median": median_delta,
            "baseline.mad": baseline["mad"],
            "candidate.mad": candidate["mad"],
            "baseline.range": baseline["range"],
            "candidate.range": candidate["range"],
        }
        direction = metric_directions.get(metric_name)
        if direction:
            values["effect"] = (
                median_delta if direction == "maximize" else -median_delta
            )
        comparison[metric_name] = values
        for statistic, value in values.items():
            score: dict[str, Any] = {
                "score_id": uuid5(
                    NAMESPACE_URL,
                    f"deepwiki-bench:replicate-comparison-score:{identity}:{statistic}.{metric_name}",
                ).hex,
                "name": f"{statistic}.{metric_name}",
                "value": value,
            }
            if statistic == "effect":
                score["direction"] = direction
            scores.append(score)
    return trace_id, session_id, metadata, scores, comparison


def export_replicate_comparison(
    baseline_runs: Sequence[RunRecord],
    candidate_runs: Sequence[RunRecord],
    langfuse: Any,
    metric_directions: Mapping[str, str] | None = None,
    require_matched_questions: bool = False,
) -> tuple[str, int]:
    return _export_replicate_comparison_data(
        _replicate_comparison_data(
            baseline_runs,
            candidate_runs,
            metric_directions,
            require_matched_questions,
        ),
        langfuse,
    )


def _export_replicate_comparison_data(
    comparison_data: tuple[
        str, str, dict[str, Any], list[dict[str, Any]], dict[str, Any]
    ],
    langfuse: Any,
) -> tuple[str, int]:
    from langfuse import propagate_attributes

    trace_id, session_id, metadata, scores, comparison = comparison_data
    with (
        propagate_attributes(session_id=session_id),
        langfuse.start_as_current_observation(
            trace_context={"trace_id": trace_id},
            as_type="span",
            name="deepwiki-benchmark-replicate-comparison",
            input={"kind": "aggregate-replicate-comparison"},
            metadata=metadata,
        ) as observation,
    ):
        output = {
            "median_delta_definition": "candidate median - baseline median",
            "spread_definitions": {
                "mad": "median absolute deviation from the median",
                "range": "maximum minus minimum",
            },
            "question_set_status": metadata["question_set_status"],
            "metrics": comparison,
        }
        if "metric_directions" in metadata:
            output["effect_definition"] = (
                "positive values agree with the operator-declared direction"
            )
            output["metric_directions"] = metadata["metric_directions"]
        observation.update(output=output)

    for score in scores:
        score_metadata = {
            "baseline_variant": metadata["baseline_variant"],
            "candidate_variant": metadata["candidate_variant"],
            "baseline_replicate_count": metadata["baseline_replicate_count"],
            "candidate_replicate_count": metadata["candidate_replicate_count"],
        }
        if "direction" in score:
            score_metadata["metric_direction"] = score["direction"]
        langfuse.create_score(
            score_id=score["score_id"],
            trace_id=trace_id,
            name=score["name"],
            value=score["value"],
            data_type="NUMERIC",
            metadata=score_metadata,
        )
    langfuse.flush()
    return trace_id, len(scores)


def replicate_comparison_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare benchmark variants using repeated runs per variant."
    )
    parser.add_argument(
        "--baseline",
        nargs="+",
        type=Path,
        required=True,
        help="Two or more baseline-variant run.json files",
    )
    parser.add_argument(
        "--candidate",
        nargs="+",
        type=Path,
        required=True,
        help="Two or more candidate-variant run.json files",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Allow sending the allowlisted comparison off this machine.",
    )
    parser.add_argument(
        "--maximize",
        action="append",
        default=[],
        metavar="METRIC",
        help="Declare a metric higher-is-better; may be repeated.",
    )
    parser.add_argument(
        "--minimize",
        action="append",
        default=[],
        metavar="METRIC",
        help="Declare a metric lower-is-better; may be repeated.",
    )
    parser.add_argument(
        "--require-matched-questions",
        action="store_true",
        help="Reject comparisons unless every run has the same question-set digest.",
    )
    args = parser.parse_args(argv)
    try:
        baseline_runs = [
            RunRecord.model_validate_json(path.read_text(encoding="utf-8"))
            for path in args.baseline
        ]
        candidate_runs = [
            RunRecord.model_validate_json(path.read_text(encoding="utf-8"))
            for path in args.candidate
        ]
        metric_directions = _collect_metric_directions(
            args.maximize, args.minimize
        )
        comparison_data = _replicate_comparison_data(
            baseline_runs,
            candidate_runs,
            metric_directions,
            args.require_matched_questions,
        )
        _configure_langfuse_environment(allow_remote=args.allow_remote)
        from langfuse import get_client

        trace_id, score_count = _export_replicate_comparison_data(
            comparison_data, get_client()
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(
        f"Compared {len(baseline_runs)} baseline and "
        f"{len(candidate_runs)} candidate replicates: "
        f"{score_count} scores; trace {trace_id}"
    )
    return 0


def compare_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare aggregate metrics from two benchmark run.json files."
    )
    parser.add_argument("baseline", type=Path, help="Baseline canonical run.json")
    parser.add_argument("candidate", type=Path, help="Candidate canonical run.json")
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Allow sending the allowlisted comparison off this machine.",
    )
    args = parser.parse_args(argv)
    try:
        baseline = RunRecord.model_validate_json(
            args.baseline.read_text(encoding="utf-8")
        )
        candidate = RunRecord.model_validate_json(
            args.candidate.read_text(encoding="utf-8")
        )
        _configure_langfuse_environment(allow_remote=args.allow_remote)
        from langfuse import get_client

        trace_id, score_count = export_comparison(
            baseline, candidate, get_client()
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(
        f"Compared {baseline.run_id} vs {candidate.run_id}: "
        f"{score_count} delta scores; trace {trace_id}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        record = RunRecord.model_validate_json(args.run_json.read_text(encoding="utf-8"))
        _configure_langfuse_environment(allow_remote=args.allow_remote)
        from langfuse import get_client

        langfuse = get_client()
        trace_id, score_count = export_run(record, langfuse)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(f"Exported run {record.run_id}: {score_count} scores; trace {trace_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
