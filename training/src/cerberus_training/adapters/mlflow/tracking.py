"""MLflow run-tracking adapter."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from cerberus_training.adapters.mlflow.client import create_client, experiment_id, wrap_error
from cerberus_training.ports.tracking import RunRef, TrackingError


class MlflowRunTracking:
    """MLflow implementation of Guardian's RunTrackingPort."""

    def __init__(
        self,
        client: Any | None = None,
        *,
        tracking_uri: str | None = None,
    ) -> None:
        self._client = client if client is not None else create_client(tracking_uri)

    @property
    def client(self) -> Any:
        return self._client

    def start_run(
        self,
        *,
        experiment: str,
        run_name: str,
        tags: Mapping[str, str] | None = None,
    ) -> RunRef:
        try:
            exp_id = experiment_id(self._client, experiment, create=True)
            if exp_id is None:
                raise RuntimeError("Unable to resolve MLflow experiment")
            run = self._client.create_run(exp_id, run_name=run_name)
            run_id = str(run.info.run_id)
            if tags:
                self.log_tags(
                    RunRef(run_id=run_id, experiment_id=exp_id, experiment=experiment),
                    tags,
                )
            return RunRef(run_id=run_id, experiment_id=exp_id, experiment=experiment)
        except TrackingError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("create MLflow run", exc) from exc

    def find_run_by_tag(
        self, experiment: str, key: str, value: str
    ) -> RunRef | None:
        try:
            exp_id = experiment_id(self._client, experiment, create=False)
            if exp_id is None:
                return None
            escaped = value.replace("\\", "\\\\").replace("'", "\\'")
            runs = self._client.search_runs(
                [exp_id],
                filter_string=f"tags.{key} = '{escaped}'",
                order_by=["attributes.start_time DESC"],
                max_results=1,
            )
            if not runs:
                return None
            run = runs[0]
            return RunRef(
                run_id=str(run.info.run_id),
                experiment_id=exp_id,
                experiment=experiment,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("search MLflow runs", exc) from exc

    def log_params(self, run: RunRef, params: Mapping[str, object]) -> None:
        try:
            for key, value in params.items():
                if value is None:
                    continue
                if isinstance(value, bool):
                    text = "true" if value else "false"
                else:
                    text = str(value)
                self._client.log_param(run.run_id, key, text)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("log MLflow params", exc) from exc

    def log_metrics(self, run: RunRef, metrics: Mapping[str, float]) -> None:
        try:
            for key, value in metrics.items():
                if isinstance(value, bool):
                    continue
                if isinstance(value, (int, float)):
                    self._client.log_metric(run.run_id, key, float(value))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("log MLflow metrics", exc) from exc

    def log_tags(self, run: RunRef, tags: Mapping[str, str]) -> None:
        try:
            for key, value in tags.items():
                if value is None:
                    continue
                self._client.set_tag(run.run_id, key, str(value))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("log MLflow tags", exc) from exc

    def log_artifacts(
        self, run: RunRef, artifacts: Sequence[Path | str]
    ) -> None:
        try:
            for artifact in artifacts:
                path = Path(artifact)
                if not path.exists():
                    continue
                if path.is_dir():
                    self._client.log_artifacts(run.run_id, str(path))
                else:
                    self._client.log_artifact(run.run_id, str(path))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("log MLflow artifacts", exc) from exc

    def terminate_run(self, run: RunRef, status: str = "FINISHED") -> None:
        try:
            self._client.set_terminated(run.run_id, status)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("terminate MLflow run", exc) from exc
