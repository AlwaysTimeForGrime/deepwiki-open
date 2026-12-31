"""Compatibility facade for Guardian MLflow logging and discovery.

This module is intentionally free of direct ``mlflow`` imports; all MLflow
provider access goes through ``guardian.tracking`` and
``guardian.adapters.mlflow``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from cerberus_training.adapters.mlflow.client import create_client
from cerberus_training.tracking import (
    EVAL_RUN_TYPE,
    OUTPUT_DIR_TAG,
    RUN_TYPE_TAG,
    GuardianTracking,
)

if TYPE_CHECKING:
    from cerberus_training.eval import EvalArgs

LOGGER = logging.getLogger(__name__)

MAX_DISCOVERED_RUNS = 200

_PARAM_KEYS = (
    "dataset",
    "split",
    "model_repo",
    "model_revision",
    "model",
    "base_url",
    "sample",
    "seed",
    "max_context",
    "output_reserve",
    "template_overhead",
    "temperature",
    "top_k",
    "top_p",
    "repeat_penalty",
    "sampling_seed",
    "timeout",
    "workers",
)
_METRIC_KEYS = (
    "n",
    "invalid",
    "accuracy",
    "balanced_accuracy",
    "f1_deny",
    "false_approve_rate",
    "false_deny_rate",
    "false_approve_count",
    "false_deny_count",
    "excluded_too_long",
    "excluded_invalid",
    "total_rows",
    "budget_tokens",
)
_LATENCY_KEYS = ("min", "p50", "mean", "max")


# pyrefly: ignore[explicit-any]
def _new_client(tracking_uri: str | None) -> Any:
    return create_client(tracking_uri)


def _param_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _collect_params(args: EvalArgs) -> dict[str, str]:
    params: dict[str, str] = {}
    for key in _PARAM_KEYS:
        value = getattr(args, key, None)
        if value is not None:
            # pyrefly: ignore[explicit-any-use]
            params[key] = _param_value(value)
    return params


def _collect_metrics(summary: Mapping[str, object]) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for key in _METRIC_KEYS:
        value = summary.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            metrics[key] = float(value)
    latency = summary.get("latency_ms")
    if isinstance(latency, Mapping):
        for key in _LATENCY_KEYS:
            # pyrefly: ignore[partially-unknown-type]
            value = latency.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                metrics[f"latency_ms_{key}"] = float(value)
    return metrics


def _experiment_id(
    # pyrefly: ignore[explicit-any]
    client: Any,
    experiment_name: str,
    *,
    create: bool,
) -> str | None:
    # pyrefly: ignore[explicit-any-use]
    experiment = client.get_experiment_by_name(experiment_name)
    if experiment is not None:
        # pyrefly: ignore[explicit-any-use]
        return str(experiment.experiment_id)
    if not create:
        return None
    # pyrefly: ignore[explicit-any-use]
    return str(client.create_experiment(experiment_name))


def _log_evaluation_with_client(
    args: EvalArgs,
    summary: Mapping[str, object],
    output_dir: Path,
    # pyrefly: ignore[explicit-any]
    client: Any,
) -> str | None:
    """Backward-compatible logging path for injected/legacy clients."""
    tracking_uri = getattr(args, "mlflow_tracking_uri", None)
    # pyrefly: ignore[implicit-bool]
    experiment_name = getattr(args, "mlflow_experiment", "guardian-eval") or "guardian-eval"
    # pyrefly: ignore[explicit-any-use]
    experiment_id = _experiment_id(client, experiment_name, create=True)
    if experiment_id is None:
        raise RuntimeError("Unable to resolve MLflow experiment")
    # pyrefly: ignore[explicit-any-use]
    run = client.create_run(experiment_id, run_name=output_dir.name)
    # pyrefly: ignore[explicit-any-use]
    run_id = str(run.info.run_id)
    try:
        for key, value in _collect_params(args).items():
            # pyrefly: ignore[explicit-any-use]
            client.log_param(run_id, key, value)
        for key, value in _collect_metrics(summary).items():
            # pyrefly: ignore[explicit-any-use]
            client.log_metric(run_id, key, value)
        # pyrefly: ignore[explicit-any-use]
        client.set_tag(run_id, RUN_TYPE_TAG, EVAL_RUN_TYPE)
        # pyrefly: ignore[explicit-any-use]
        client.set_tag(run_id, OUTPUT_DIR_TAG, str(output_dir))
        for artifact in ("summary.json", "rows.jsonl"):
            path = output_dir / artifact
            if path.is_file():
                # pyrefly: ignore[explicit-any-use]
                client.log_artifact(run_id, str(path))
        # pyrefly: ignore[explicit-any-use]
        client.set_terminated(run_id, "FINISHED")
    except Exception:
        try:
            # pyrefly: ignore[explicit-any-use]
            client.set_terminated(run_id, "FAILED")
        except Exception:  # pylint: disable=broad-exception-caught
            LOGGER.debug("Could not mark MLflow run failed", exc_info=True)
        raise
    LOGGER.info("Logged MLflow evaluation run %s", run_id)
    return run_id


def log_evaluation_run(
    args: EvalArgs,
    summary: Mapping[str, object],
    output_dir: Path,
    *,
    # pyrefly: ignore[explicit-any]
    client: Any = None,
) -> str | None:
    """Log one completed evaluation run to MLflow; returns its run id."""
    if not getattr(args, "mlflow_enabled", True):
        return None
    if client is not None:
        return _log_evaluation_with_client(args, summary, output_dir, client)
    tracking = GuardianTracking.from_eval_args(args)
    return tracking.log_evaluation(args, summary, output_dir)


def _mlflow_run_url(
    tracking_uri: str | None,
    experiment_id: str,
    run_id: str,
) -> str | None:
    # pyrefly: ignore[implicit-bool]
    if not tracking_uri:
        return None
    parsed = urlparse(tracking_uri)
    if parsed.scheme not in ("http", "https"):
        return None
    base = tracking_uri.rstrip("/")
    return f"{base}/#/experiments/{experiment_id}/runs/{run_id}"


def discover_mlflow_runs(
    tracking_uri: str | None = None,
    experiment_name: str = "guardian-eval",
    *,
    # pyrefly: ignore[explicit-any]
    client: Any = None,
    max_results: int = MAX_DISCOVERED_RUNS,
) -> list[dict[str, object]]:
    """Return evaluation runs from an MLflow experiment for the dashboard."""
    # pyrefly: ignore[explicit-any-use]
    active_client = client if client is not None else _new_client(tracking_uri)
    # pyrefly: ignore[explicit-any-use]
    experiment_id = _experiment_id(active_client, experiment_name, create=False)
    if experiment_id is None:
        return []
    # pyrefly: ignore[explicit-any-use]
    runs = active_client.search_runs(
        [experiment_id],
        filter_string=f"tags.{RUN_TYPE_TAG} = '{EVAL_RUN_TYPE}'",
        order_by=["attributes.start_time DESC"],
        max_results=max_results,
    )
    discovered: list[dict[str, object]] = []
    # pyrefly: ignore[explicit-any-use]
    for run in runs:
        # pyrefly: ignore[explicit-any-use]
        info = run.info
        # pyrefly: ignore[explicit-any-use]
        data = run.data
        # pyrefly: ignore[explicit-any-use]
        params = dict(data.params or {})
        # pyrefly: ignore[explicit-any-use]
        tags = dict(data.tags or {})
        metrics = {
            # pyrefly: ignore[explicit-any-use]
            str(key): float(value)
            # pyrefly: ignore[explicit-any-use]
            for key, value in (data.metrics or {}).items()
        }
        # pyrefly: ignore[explicit-any-use]
        run_id = str(info.run_id)
        discovered.append(
            {
                "run_id": run_id,
                # pyrefly: ignore[implicit-bool]
                "name": str(tags.get("mlflow.runName") or params.get("output") or run_id[:8]),
                "experiment": experiment_name,
                "experiment_id": experiment_id,
                # pyrefly: ignore[explicit-any-use, implicit-bool]
                "status": str(getattr(info, "status", "") or ""),
                # pyrefly: ignore[explicit-any-use]
                "start_time": getattr(info, "start_time", None),
                "metrics": metrics,
                "params": params,
                "tags": tags,
                "mlflow_url": _mlflow_run_url(tracking_uri, experiment_id, run_id),
            }
        )
    return discovered
