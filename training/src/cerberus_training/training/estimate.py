"""Offline runtime and cost estimation for SageMaker training previews."""

from __future__ import annotations

from dataclasses import dataclass

from cerberus_training.training.config import TrainingBackend, TrainingSettings

_STARTUP_OVERHEAD_SECONDS = 180
_TAIL_VARIANCE_SECONDS = 60
_GGUF_EXPORT_OVERHEAD_SECONDS = 480
_TOKENIZATION_SECONDS_PER_ROW = 0.0015
_BASELINE_SAMPLES_PER_SEC = (9.5, 11.0)


@dataclass(frozen=True)
class InstancePricing:
    """Approximate us-east-1 SageMaker pricing and single-GPU speed relative to A10G."""

    on_demand_per_hour: float
    spot_low_per_hour: float
    spot_high_per_hour: float
    gpu_speed_multiplier: float


# Approximate us-east-1 rates observed from AWS pricing and EC2 Spot history.
_INSTANCE_PRICING: dict[str, InstancePricing] = {
    "ml.g5.xlarge": InstancePricing(1.408, 0.42, 0.56, 1.0),
    "ml.g5.2xlarge": InstancePricing(1.515, 0.46, 0.85, 1.0),
    "ml.g5.4xlarge": InstancePricing(2.030, 0.65, 1.15, 1.0),
    "ml.g5.8xlarge": InstancePricing(3.060, 1.00, 1.75, 1.0),
    "ml.g5.12xlarge": InstancePricing(7.090, 2.20, 3.80, 1.0),
    "ml.g5.16xlarge": InstancePricing(5.125, 1.60, 2.80, 1.0),
    "ml.g6.xlarge": InstancePricing(1.127, 0.38, 0.68, 1.0),
    "ml.g6.2xlarge": InstancePricing(1.320, 0.45, 0.78, 1.0),
    "ml.g6e.xlarge": InstancePricing(2.605, 0.85, 1.55, 2.1),
    "ml.g6e.2xlarge": InstancePricing(3.100, 1.00, 1.85, 2.1),
}


@dataclass(frozen=True)
class TrainingEstimate:
    """Structured runtime and cost estimate for dry-run and confirmation previews."""

    runtime_min_seconds: int | None
    runtime_max_seconds: int | None
    cost_min_usd: float | None
    cost_max_usd: float | None
    max_run_cap_usd: float | None
    runtime_summary: str
    cost_summary: str


def _format_compact_duration(seconds: int) -> str:
    total = max(1, seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def _batch_factor(batch_size: int) -> float:
    if batch_size <= 4:
        return 0.85
    if batch_size <= 12:
        return 1.0
    return 1.15


def _throughput_bounds(
    settings: TrainingSettings,
    pricing: InstancePricing | None,
) -> tuple[float, float]:
    base_low, base_high = _BASELINE_SAMPLES_PER_SEC
    gpu_factor = pricing.gpu_speed_multiplier if pricing is not None else 1.0
    liger_low, liger_high = (1.25, 1.45) if settings.use_liger_kernel else (1.0, 1.0)
    gc_low, gc_high = (1.0, 1.0) if settings.gradient_checkpointing else (1.20, 1.35)
    vocab_factor = 1.15 if "32k" in settings.base_model.lower() else 1.0
    seq_factor = max(0.25, min(2.0, 1536.0 / settings.max_seq_length))
    batch_factor = _batch_factor(settings.batch_size)
    common = gpu_factor * vocab_factor * seq_factor * batch_factor
    return (
        base_low * common * liger_low * gc_low,
        base_high * common * liger_high * gc_high,
    )


def _format_cost_summary(
    settings: TrainingSettings,
    pricing: InstancePricing | None,
    runtime_min_seconds: int,
    runtime_max_seconds: int,
) -> tuple[float | None, float | None, float | None, str]:
    if pricing is None:
        return (
            None,
            None,
            None,
            f"(rate unavailable for {settings.instance_type})",
        )
    max_cap = round(pricing.on_demand_per_hour * (settings.max_run / 3600.0), 2)
    od_min = round(pricing.on_demand_per_hour * (runtime_min_seconds / 3600.0), 2)
    od_max = round(pricing.on_demand_per_hour * (runtime_max_seconds / 3600.0), 2)
    if settings.spot:
        spot_min = round(pricing.spot_low_per_hour * (runtime_min_seconds / 3600.0), 2)
        spot_max = round(pricing.spot_high_per_hour * (runtime_max_seconds / 3600.0), 2)
        summary = (
            f"~${spot_min:.2f}–${spot_max:.2f} Spot est. "
            f"(on-demand ~${od_min:.2f}–${od_max:.2f}; max-run cap ${max_cap:.2f})"
        )
        return spot_min, spot_max, max_cap, summary

    summary = (
        f"~${od_min:.2f}–${od_max:.2f} on-demand "
        f"(${pricing.on_demand_per_hour:.2f}/hr; max-run cap ${max_cap:.2f})"
    )
    return od_min, od_max, max_cap, summary


def estimate_training(
    settings: TrainingSettings,
    *,
    dataset_rows: int | None,
    dataset_bytes: int | None = None,
) -> TrainingEstimate:
    """Estimate wall-clock training runtime and USD cost without AWS network calls."""
    if (
        settings.backend is TrainingBackend.SFT_TRAINER
        and settings.effective_sft_compute == "serverless"
    ):
        return TrainingEstimate(
            runtime_min_seconds=None,
            runtime_max_seconds=None,
            cost_min_usd=None,
            cost_max_usd=None,
            max_run_cap_usd=None,
            runtime_summary="(managed serverless — depends on queue & model size)",
            cost_summary="(billed by SageMaker serverless token metering)",
        )

    effective_rows = dataset_rows
    if effective_rows is None and dataset_bytes is not None and dataset_bytes > 0:
        effective_rows = max(1, round(dataset_bytes / 4000))
    if effective_rows is None:
        return TrainingEstimate(
            runtime_min_seconds=None,
            runtime_max_seconds=None,
            cost_min_usd=None,
            cost_max_usd=None,
            max_run_cap_usd=None,
            runtime_summary="(unknown — reused S3 dataset row count not inspected)",
            cost_summary="(unknown — reused S3 dataset row count not inspected)",
        )

    pricing = _INSTANCE_PRICING.get(settings.instance_type)
    low_sps, high_sps = _throughput_bounds(settings, pricing)
    total_examples = max(1, effective_rows) * settings.epochs
    gguf_overhead = _GGUF_EXPORT_OVERHEAD_SECONDS if settings.export_gguf else 0
    fixed_seconds = (
        _STARTUP_OVERHEAD_SECONDS
        + int(max(0, effective_rows) * _TOKENIZATION_SECONDS_PER_ROW)
        + gguf_overhead
    )
    runtime_min = max(60, round(fixed_seconds + total_examples / high_sps))
    runtime_max = max(
        runtime_min,
        round(fixed_seconds + _TAIL_VARIANCE_SECONDS + total_examples / low_sps),
    )
    runtime_summary = (
        f"~{_format_compact_duration(runtime_min)}–"
        f"{_format_compact_duration(runtime_max)}"
    )
    if settings.spot:
        runtime_summary += " (+ spot capacity wait)"

    cost_min, cost_max, max_cap, cost_summary = _format_cost_summary(
        settings,
        pricing,
        runtime_min,
        runtime_max,
    )
    return TrainingEstimate(
        runtime_min_seconds=runtime_min,
        runtime_max_seconds=runtime_max,
        cost_min_usd=cost_min,
        cost_max_usd=cost_max,
        max_run_cap_usd=max_cap,
        runtime_summary=runtime_summary,
        cost_summary=cost_summary,
    )
