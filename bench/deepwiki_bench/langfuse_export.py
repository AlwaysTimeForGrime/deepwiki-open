"""Export aggregate metrics from canonical benchmark runs to Langfuse."""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
from typing import Any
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

    scores: list[dict[str, Any]] = []
    for node in run.nodes:
        for metric_name, value in sorted(node.metrics.items()):
            metric_value = float(value)
            if not math.isfinite(metric_value):
                raise ValueError(f"Non-finite metric value for {node.node_id}.{metric_name}.")
            score_name = f"{node.node_id}.{metric_name}"
            score_id = uuid5(
                NAMESPACE_URL,
                f"deepwiki-bench:score:{run.run_id}:{score_name}",
            ).hex
            scores.append(
                {
                    "score_id": score_id,
                    "name": score_name,
                    "value": metric_value,
                }
            )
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
