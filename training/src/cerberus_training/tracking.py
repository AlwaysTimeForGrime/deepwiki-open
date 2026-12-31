"""Guardian-owned application facade over tracking ports (fail-open, no MLflow imports)."""

from __future__ import annotations

import hashlib
import logging
import subprocess
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from cerberus_training.adapters.mlflow.noop import NoopPlatform
from cerberus_training.diagnostics import GuardianDiagnostics
from cerberus_training.metrics import EvalRecord
from cerberus_training.ports.diagnostics import JudgePort
from cerberus_training.ports.evaluation import DatasetRef
from cerberus_training.ports.models import ModelVersionRef
from cerberus_training.ports.platform import TrackingPlatform
from cerberus_training.ports.prompts import PromptRef
from cerberus_training.ports.tracking import RunRef
from cerberus_training.ports.tracing import SpanRecord, TraceRecord
from cerberus_training.prompt import load_prompt
from cerberus_training.training.diagnostics import redact_text, redact_value

if TYPE_CHECKING:
    from cerberus_training.eval import EvalArgs

LOGGER = logging.getLogger(__name__)

RUN_TYPE_TAG = "guardian.run_type"
EVAL_RUN_TYPE = "evaluation"
TRAINING_RUN_TYPE = "training"
OUTPUT_DIR_TAG = "guardian.output_dir"
PROMPT_NAME = "guardian-system-prompt"
PROMPT_ALIAS = "current"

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
_SLICE_METRIC_KEYS = (
    "n",
    "invalid",
    "accuracy",
    "balanced_accuracy",
    "f1_deny",
    "false_approve_rate",
    "false_deny_rate",
    "false_approve_count",
    "false_deny_count",
)


@dataclass(frozen=True)
class TrackingConfig:
    """Runtime configuration for one Guardian tracking facade."""

    enabled: bool = True
    tracking_uri: str | None = None
    experiment: str = "guardian-eval"
    trace_max_rows: int = 1000
    capture_io: bool = True
    judge_enabled: bool = False
    judge_model: str | None = None
    judge_base_url: str | None = None
    judge_criterion: str = "rationale_grounded"
    judge_max_rows: int = 100
    judge_seed: int = 2026
    judge_timeout_seconds: float = 30.0
    judge_max_concurrency: int = 2
    judge_max_input_chars: int = 8000


@dataclass(frozen=True)
class EvaluationTraceContext:
    """In-process evaluation records/system prompt available during logging."""

    records: Sequence[EvalRecord]
    system_prompt: str


_EVAL_CONTEXT: ContextVar[EvaluationTraceContext | None] = ContextVar(
    "guardian_evaluation_trace_context", default=None
)


@contextmanager
def evaluation_context(
    records: Sequence[EvalRecord], system_prompt: str
):
    """Bind evaluation records to the compatibility logging call."""
    token = _EVAL_CONTEXT.set(EvaluationTraceContext(records, system_prompt))
    try:
        yield
    finally:
        _EVAL_CONTEXT.reset(token)


def current_evaluation_context() -> EvaluationTraceContext | None:
    """Return the active evaluation trace context, if any."""
    return _EVAL_CONTEXT.get()


def _param_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _collect_params(args: EvalArgs) -> dict[str, str]:
    params: dict[str, str] = {}
    for key in _PARAM_KEYS:
        value = getattr(args, key, None)
        if value is not None:
            params[key] = _param_value(value)
    return params


def _sanitize_metric_key(value: object) -> str:
    text = str(value)
    return "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in text)


def _collect_metrics(summary: Mapping[str, object]) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for key in _METRIC_KEYS:
        value = summary.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            metrics[key] = float(value)
    latency = summary.get("latency_ms")
    if isinstance(latency, Mapping):
        for key in _LATENCY_KEYS:
            value = latency.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                metrics[f"latency_ms_{key}"] = float(value)
    slices = summary.get("slices")
    if isinstance(slices, Mapping):
        for slice_kind, groups in slices.items():
            if not isinstance(groups, Mapping):
                continue
            for group_name, values in groups.items():
                if not isinstance(values, Mapping):
                    continue
                prefix = (
                    f"slice_{_sanitize_metric_key(slice_kind)}_"
                    f"{_sanitize_metric_key(group_name)}"
                )
                for key in _SLICE_METRIC_KEYS:
                    value = values.get(key)
                    if isinstance(value, (int, float)) and not isinstance(
                        value, bool
                    ):
                        metrics[f"{prefix}_{key}"] = float(value)
    return metrics


def _git_revision() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[3],
            check=True,
            capture_output=True,
            text=True,
            timeout=3,
        )
        revision = completed.stdout.strip()
        return revision or None
    except (OSError, subprocess.SubprocessError):
        return None


def _prompt_digest(template: str) -> str:
    return hashlib.sha256(template.encode("utf-8")).hexdigest()


def _sanitize_endpoint(uri: str | None) -> str:
    """Remove URL userinfo before logging a judge endpoint."""
    if not uri:
        return ""
    parsed = urlparse(uri.strip())
    if parsed.scheme in ("http", "https") and "@" in parsed.netloc:
        parsed = parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[-1])
    return parsed.geturl().rstrip("/")


def _redact_capture(value: object, name: str = "capture") -> object:
    """Recursively redact token patterns and secret-looking keys in capture data."""
    if isinstance(value, Mapping):
        return {
            str(key): _redact_capture(
                redact_value(key, item), name=str(key)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_capture(item, name=name) for item in value]
    if isinstance(value, str):
        redacted = redact_value(name, value)
        return redact_text(str(redacted))
    return redact_value(name, value)


class GuardianTracking:
    """Application facade coordinating tracking ports with fail-open behavior."""

    def __init__(
        self,
        platform: TrackingPlatform,
        config: TrackingConfig,
        *,
        judge: JudgePort | None = None,
        diagnostics: GuardianDiagnostics | None = None,
    ) -> None:
        self.platform = platform
        self.config = config
        self.judge = judge
        self.diagnostics = diagnostics or GuardianDiagnostics()
        self._model_name = "guardian"

    @classmethod
    def from_config(cls, config: TrackingConfig) -> GuardianTracking:
        """Build a facade backed by MLflow when enabled, else Null Object."""
        if not config.enabled:
            return cls(NoopPlatform(), config)
        try:
            from cerberus_training.adapters.mlflow import (
                build_mlflow_platform,
            )  # pylint: disable=import-outside-toplevel

            platform = build_mlflow_platform(config.tracking_uri)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning("MLflow unavailable; tracking disabled: %s", exc)
            return cls(NoopPlatform(), config)
        judge: JudgePort | None = None
        if config.judge_enabled:
            if not config.judge_model or not config.judge_base_url:
                LOGGER.warning(
                    "Judge disabled: explicit model and base URL are required"
                )
            else:
                try:
                    from cerberus_training.adapters.mlflow.judge import (
                        OpenAiCompatibleJudge,
                    )  # pylint: disable=import-outside-toplevel

                    judge = OpenAiCompatibleJudge(
                        model=config.judge_model,
                        base_url=config.judge_base_url,
                        timeout=config.judge_timeout_seconds,
                    )
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    LOGGER.warning(
                        "Judge unavailable; judge diagnostics disabled: %s",
                        redact_text(str(exc)),
                    )
        return cls(platform, config, judge=judge)

    @classmethod
    def from_eval_args(cls, args: EvalArgs) -> GuardianTracking:
        """Build a facade from evaluation settings/args."""
        traces_enabled = bool(getattr(args, "mlflow_traces", True))
        trace_max_rows = (
            int(getattr(args, "mlflow_trace_max_rows", 1000))
            if traces_enabled
            else 0
        )
        config = TrackingConfig(
            enabled=bool(getattr(args, "mlflow_enabled", True)),
            tracking_uri=getattr(args, "mlflow_tracking_uri", None),
            experiment=getattr(args, "mlflow_experiment", "guardian-eval")
            or "guardian-eval",
            trace_max_rows=trace_max_rows,
            capture_io=bool(getattr(args, "mlflow_capture_io", True)),
            judge_enabled=bool(getattr(args, "mlflow_judge_enabled", False)),
            judge_model=getattr(args, "mlflow_judge_model", None),
            judge_base_url=getattr(args, "mlflow_judge_base_url", None),
            judge_criterion=str(
                getattr(args, "mlflow_judge_criterion", "rationale_grounded")
                or "rationale_grounded"
            ),
            judge_max_rows=int(getattr(args, "mlflow_judge_max_rows", 100)),
            judge_seed=int(getattr(args, "mlflow_judge_seed", 2026)),
            judge_timeout_seconds=float(
                getattr(args, "mlflow_judge_timeout_seconds", 30.0)
            ),
            judge_max_concurrency=int(
                getattr(args, "mlflow_judge_max_concurrency", 2)
            ),
            judge_max_input_chars=int(
                getattr(args, "mlflow_judge_max_input_chars", 8000)
            ),
        )
        return cls.from_config(config)

    @classmethod
    def from_training_settings(cls, settings: Any) -> GuardianTracking:
        """Build a facade from TrainingSettings."""
        config = TrackingConfig(
            enabled=bool(getattr(settings, "mlflow_enabled", True)),
            tracking_uri=getattr(settings, "mlflow_tracking_uri", None),
            experiment=getattr(settings, "mlflow_experiment", "guardian-train")
            or "guardian-train",
            trace_max_rows=0,
            capture_io=True,
        )
        return cls.from_config(config)

    def _trace_for_record(
        self,
        record: EvalRecord,
        context: EvaluationTraceContext,
        run_id: str,
    ) -> TraceRecord:
        capture_io = self.config.capture_io
        attributes: dict[str, object] = {
            "guardian.row_index": record.index,
            "guardian.expected": record.expected,
            "guardian.predicted": record.predicted or "invalid",
            "guardian.valid": record.valid,
            "guardian.category": record.category,
            "guardian.difficulty": record.difficulty,
            "guardian.length_bucket": record.length_bucket,
            "guardian.lang": record.lang,
            "guardian.tokenize_ms": float(getattr(record, "tokenize_ms", 0.0)),
            "guardian.completion_ms": float(
                getattr(record, "completion_ms", 0.0)
            ),
        }
        inputs = (
            _redact_capture(
                {
                    "system_prompt": context.system_prompt,
                    "text": getattr(record, "input_text", ""),
                }
            )
            if capture_io
            else None
        )
        outputs = (
            _redact_capture(
                {
                    "reason": record.reason,
                    "decision": record.predicted,
                    "valid": record.valid,
                    "error": record.error,
                }
            )
            if capture_io
            else None
        )
        spans = (
            SpanRecord(
                name="guardian.tokenize",
                span_type="TOKENIZE",
                attributes={
                    "duration_ms": float(getattr(record, "tokenize_ms", 0.0))
                },
            ),
            SpanRecord(
                name="guardian.complete",
                span_type="LLM",
                inputs={"model": getattr(self, "_model_name", "guardian")},
                outputs={"decision": record.predicted} if capture_io else None,
                attributes={
                    "duration_ms": float(
                        getattr(record, "completion_ms", record.latency_ms)
                    )
                },
            ),
        )
        return TraceRecord(
            name="guardian.eval.row",
            inputs=inputs,
            outputs=outputs,
            attributes=attributes,
            tags={
                "guardian.eval_run_id": run_id,
                "guardian.row_index": str(record.index),
                "guardian.expected": record.expected,
                "guardian.predicted": record.predicted or "invalid",
                "guardian.valid": "true" if record.valid else "false",
                "guardian.category": record.category,
                "guardian.difficulty": record.difficulty,
                "guardian.length_bucket": record.length_bucket,
                "guardian.lang": record.lang,
            },
            spans=spans,
            assessments=self.diagnostics.deterministic_assessments(record),
        )

    def _log_judge_diagnostics(
        self,
        run: RunRef,
        trace_pairs: Sequence[tuple[str, EvalRecord]],
        system_prompt: str,
    ) -> None:
        """Run opt-in judge calls for a bounded sample; failures stay fail-open."""
        if (
            not self.config.judge_enabled
            or self.judge is None
            or not trace_pairs
        ):
            return
        judge = self.judge
        criterion = self.diagnostics.load_criterion(self.config.judge_criterion)
        selected = self.diagnostics.select_judge_rows(
            trace_pairs,
            max_rows=self.config.judge_max_rows,
            seed=self.config.judge_seed,
        )
        endpoint = _sanitize_endpoint(self.config.judge_base_url)
        model = self.config.judge_model or "judge"
        rubric_version = f"{criterion.name}/{criterion.version}"
        base_metadata: dict[str, object] = {
            "guardian.judge_model": model,
            "guardian.judge_endpoint": endpoint,
            "guardian.judge_criterion": criterion.name,
            "guardian.judge_rubric_version": rubric_version,
            "guardian.judge_rubric_sha256": criterion.rubric_sha256,
            "guardian.judge_seed": self.config.judge_seed,
        }
        tags = {
            "guardian.judge_model": model,
            "guardian.judge_endpoint": endpoint,
            "guardian.judge_criterion": criterion.name,
            "guardian.judge_rubric_version": rubric_version,
            "guardian.judge_rubric_sha256": criterion.rubric_sha256,
            "guardian.judge_seed": str(self.config.judge_seed),
            "guardian.judge_max_rows": str(self.config.judge_max_rows),
            "guardian.judge_selected_count": str(len(selected)),
            "guardian.judge_selected_indices": ",".join(
                str(record.index) for _, record in selected
            ),
        }
        try:
            self.platform.runs.log_tags(run, tags)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning(
                "MLflow judge provenance tagging failed: %s",
                redact_text(str(exc)),
            )

        jobs = []
        for trace_id, record in selected:
            request = self.diagnostics.prepare_judge_request(
                criterion=criterion,
                record=record,
                system_prompt=system_prompt,
                max_input_chars=self.config.judge_max_input_chars,
            )
            jobs.append((trace_id, record, request))

        def call_judge(job):
            trace_id, record, request = job
            try:
                return trace_id, record, judge.judge(request), None
            except Exception as exc:  # pylint: disable=broad-exception-caught
                return trace_id, record, None, exc

        results = []
        workers = max(1, self.config.judge_max_concurrency)
        if workers > 1 and len(jobs) > 1:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [executor.submit(call_judge, job) for job in jobs]
                results = [future.result() for future in futures]
        else:
            results = [call_judge(job) for job in jobs]

        for trace_id, record, result, error in results:
            if error is not None or result is None:
                LOGGER.warning(
                    "MLflow judge failed for row %s: %s",
                    record.index,
                    redact_text(str(error)),
                )
                continue
            metadata = dict(base_metadata)
            metadata["guardian.judge_row_index"] = record.index
            try:
                self.platform.evaluation.log_feedback(
                    trace_id,
                    name=f"judge.{criterion.name}",
                    value=result.value,
                    rationale=self.diagnostics.sanitize_rationale(
                        result.rationale
                    ),
                    source_type="LLM_JUDGE",
                    source_id=model,
                    metadata=metadata,
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                LOGGER.warning(
                    "MLflow judge assessment logging failed for row %s: %s",
                    record.index,
                    redact_text(str(exc)),
                )

    def log_evaluation(
        self,
        args: EvalArgs,
        summary: Mapping[str, object],
        output_dir: Path,
    ) -> str | None:
        """Log an evaluation run and its bounded traces; fail-open."""
        if not self.config.enabled:
            return None
        run: RunRef | None = None
        try:
            run = self.platform.runs.start_run(
                experiment=self.config.experiment,
                run_name=Path(output_dir).name,
                tags={RUN_TYPE_TAG: EVAL_RUN_TYPE},
            )
            if run is None:
                return None
            params = _collect_params(args)
            metrics = _collect_metrics(summary)
            tags: dict[str, str] = {
                RUN_TYPE_TAG: EVAL_RUN_TYPE,
                OUTPUT_DIR_TAG: str(output_dir),
            }
            git_revision = _git_revision()
            if git_revision:
                tags["guardian.git_commit"] = git_revision
            model_repo = getattr(args, "model_repo", None)
            if model_repo:
                tags["guardian.model_repo"] = str(model_repo)
                tags["guardian.quant"] = str(model_repo).rsplit(":", 1)[-1] if ":" in str(model_repo) else "unknown"
            model_revision = getattr(args, "model_revision", None)
            if model_revision:
                tags["guardian.model_revision"] = str(model_revision)

            template = load_prompt()
            digest = _prompt_digest(template)
            try:
                prompt_ref: PromptRef | None = self.platform.prompts.ensure_prompt(
                    name=PROMPT_NAME,
                    template=template,
                    alias=PROMPT_ALIAS,
                    tags={"guardian.prompt_sha256": digest},
                    experiment=self.config.experiment,
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                LOGGER.warning("MLflow prompt registration failed: %s", exc)
                prompt_ref = None
            if prompt_ref is not None:
                tags.update(
                    {
                        "guardian.prompt_name": prompt_ref.name,
                        "guardian.prompt_version": str(prompt_ref.version),
                        "guardian.prompt_alias": prompt_ref.alias
                        or PROMPT_ALIAS,
                        "guardian.prompt_sha256": prompt_ref.sha256 or digest,
                    }
                )
            else:
                tags["guardian.prompt_sha256"] = digest

            dataset_name = getattr(args, "dataset", None)
            split = getattr(args, "split", None)
            if dataset_name:
                tags["guardian.dataset_name"] = str(dataset_name)
                if split:
                    tags["guardian.dataset_split"] = str(split)

            self.platform.runs.log_params(run, params)
            self.platform.runs.log_metrics(run, metrics)
            self.platform.runs.log_tags(run, tags)
            if dataset_name:
                self.platform.evaluation.log_dataset_reference(
                    run,
                    DatasetRef(
                        name=str(dataset_name),
                        source=f"hf://datasets/{dataset_name}",
                        split=str(split) if split else None,
                        rows=getattr(args, "sample", None) or None,
                    ),
                )
            artifacts = [
                Path(output_dir) / "summary.json",
                Path(output_dir) / "rows.jsonl",
            ]
            self.platform.runs.log_artifacts(
                run, [path for path in artifacts if path.exists()]
            )

            context = current_evaluation_context()
            if context is not None and self.config.trace_max_rows > 0:
                self._model_name = str(getattr(args, "model", "guardian"))
                trace_pairs: list[tuple[str, EvalRecord]] = []
                try:
                    for record in context.records[: self.config.trace_max_rows]:
                        trace = self._trace_for_record(record, context, run.run_id)
                        trace_id = self.platform.tracing.emit_trace(
                            experiment=self.config.experiment, trace=trace
                        )
                        if trace_id:
                            trace_pairs.append((trace_id, record))
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    LOGGER.warning("MLflow trace logging failed: %s", exc)
                try:
                    self.platform.tracing.flush_traces()
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    LOGGER.warning("MLflow trace flush failed: %s", exc)
                try:
                    self._log_judge_diagnostics(
                        run, trace_pairs, context.system_prompt
                    )
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    LOGGER.warning(
                        "MLflow judge diagnostics failed: %s",
                        redact_text(str(exc)),
                    )
            self.platform.runs.terminate_run(run, "FINISHED")
            return run.run_id
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if run is not None:
                try:
                    self.platform.runs.terminate_run(run, "FAILED")
                except Exception:  # pylint: disable=broad-exception-caught
                    pass
            LOGGER.warning("MLflow logging failed: %s", exc)
            return None

    def start_training_run(
        self,
        *,
        run_name: str,
        params: Mapping[str, object],
        tags: Mapping[str, str],
    ) -> RunRef | None:
        """Create a training run (or return None if disabled/failing)."""
        if not self.config.enabled:
            return None
        try:
            all_tags = dict(tags)
            all_tags.setdefault(RUN_TYPE_TAG, TRAINING_RUN_TYPE)
            run = self.platform.runs.start_run(
                experiment=self.config.experiment,
                run_name=run_name,
                tags=all_tags,
            )
            if run is None:
                return None
            self.platform.runs.log_params(run, params)
            self.platform.runs.log_tags(run, all_tags)
            return run
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning("MLflow training logging failed: %s", exc)
            return None

    def find_training_run(self, job_name: str) -> RunRef | None:
        """Find an existing training run by SageMaker job name."""
        if not self.config.enabled:
            return None
        try:
            return self.platform.runs.find_run_by_tag(
                self.config.experiment,
                "guardian.sagemaker_job_name",
                job_name,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning("MLflow training lookup failed: %s", exc)
            return None

    def update_training_run(
        self,
        run: RunRef | None,
        *,
        tags: Mapping[str, str] | None = None,
        metrics: Mapping[str, float] | None = None,
    ) -> None:
        """Update mutable training tags/metrics; fail-open."""
        if run is None or not self.config.enabled:
            return
        try:
            if metrics:
                self.platform.runs.log_metrics(run, metrics)
            if tags:
                self.platform.runs.log_tags(run, tags)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning("MLflow training update failed: %s", exc)

    def finish_training_run(
        self,
        run: RunRef | None,
        *,
        status: str,
        tags: Mapping[str, str] | None = None,
        metrics: Mapping[str, float] | None = None,
    ) -> None:
        """Finish a training run with terminal status; fail-open."""
        if run is None or not self.config.enabled:
            return
        try:
            if metrics:
                self.platform.runs.log_metrics(run, metrics)
            if tags:
                self.platform.runs.log_tags(run, tags)
            self.platform.runs.terminate_run(run, status)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning("MLflow training termination failed: %s", exc)

    def register_model_version(
        self,
        *,
        name: str,
        source: str,
        run_id: str | None = None,
        description: str | None = None,
        tags: Mapping[str, str] | None = None,
        alias: str | None = None,
    ) -> ModelVersionRef | None:
        """Register an external model-version reference; fail-open."""
        if not self.config.enabled:
            return None
        try:
            return self.platform.models.register_model_version(
                name=name,
                source=source,
                run_id=run_id,
                description=description,
                tags=tags,
                alias=alias,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning("MLflow model registration failed: %s", exc)
            return None
