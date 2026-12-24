"""Validate and evaluate explicit benchmark promotion policies."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import math
from pathlib import Path
from typing import Literal, NoReturn, TypedDict, assert_never, cast


type MetricDirection = Literal["maximize", "minimize"]
type GateStatus = Literal["PASS", "FAIL", "INCONCLUSIVE"]


class BootstrapConfig(TypedDict):
    samples: int
    confidence_level: float


class MetricRule(TypedDict):
    direction: MetricDirection
    minimum_improvement: float
    maximum_regression: float


class PromotionPolicy(TypedDict):
    schema_version: Literal[1]
    bootstrap: BootstrapConfig
    metrics: dict[str, MetricRule]
    policy_sha256: str


class MetricDecision(TypedDict):
    status: GateStatus
    direction: MetricDirection
    minimum_improvement: float
    maximum_regression: float
    effect_ci_lower: float
    effect_ci_upper: float


class PromotionDecision(TypedDict):
    status: GateStatus
    policy_sha256: str
    metrics: dict[str, MetricDecision]


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON policy key: {key}.")
        result[key] = value
    return result


def _reject_nonfinite_constant(value: str) -> NoReturn:
    raise ValueError(f"Non-finite JSON number is not allowed: {value}.")


def _json_object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object.")
    raw_dict = cast(dict[object, object], value)
    if any(not isinstance(key, str) for key in raw_dict):
        raise ValueError(f"{label} keys must be strings.")
    return cast(dict[str, object], raw_dict)


def _exact_keys(
    value: object, expected: set[str], label: str
) -> dict[str, object]:
    result = _json_object(value, label)
    actual = set(result)
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing or extra:
        raise ValueError(
            f"{label} fields differ from schema; missing={missing}, unexpected={extra}."
        )
    return result


def _finite_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number.")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} must be a finite number.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number.")
    return number


def _nonnegative_number(value: object, label: str) -> float:
    number = _finite_number(value, label)
    if number < 0:
        raise ValueError(f"{label} must be nonnegative.")
    return number


def load_promotion_policy(path: Path) -> PromotionPolicy:
    """Load a strict version-1 policy and attach its canonical SHA-256."""
    try:
        raw: object = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_nonfinite_constant,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid promotion policy JSON: {exc.msg}.") from exc

    root = _exact_keys(
        raw, {"schema_version", "bootstrap", "metrics"}, "Promotion policy"
    )
    version = root["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise ValueError("Promotion policy schema_version must be integer 1.")

    bootstrap = _exact_keys(
        root["bootstrap"], {"samples", "confidence_level"}, "bootstrap"
    )
    samples = bootstrap["samples"]
    if isinstance(samples, bool) or not isinstance(samples, int):
        raise ValueError("bootstrap.samples must be an integer.")
    if not 100 <= samples <= 50_000:
        raise ValueError("bootstrap.samples must be between 100 and 50000.")
    confidence_level = _finite_number(
        bootstrap["confidence_level"], "bootstrap.confidence_level"
    )
    if not 0 < confidence_level < 1:
        raise ValueError(
            "bootstrap.confidence_level must be strictly between 0 and 1."
        )

    raw_metrics = _json_object(root["metrics"], "metrics")
    if not raw_metrics:
        raise ValueError("metrics must be a non-empty object.")
    metrics: dict[str, MetricRule] = {}
    for name in sorted(raw_metrics):
        if not name:
            raise ValueError("Metric names must be non-empty strings.")
        rule = _exact_keys(
            raw_metrics[name],
            {"direction", "minimum_improvement", "maximum_regression"},
            f"metrics.{name}",
        )
        metrics[name] = {
            "direction": _parse_direction(
                rule["direction"], f"metrics.{name}.direction"
            ),
            "minimum_improvement": _nonnegative_number(
                rule["minimum_improvement"], f"metrics.{name}.minimum_improvement"
            ),
            "maximum_regression": _nonnegative_number(
                rule["maximum_regression"], f"metrics.{name}.maximum_regression"
            ),
        }

    normalized_without_hash: dict[str, object] = {
        "schema_version": 1,
        "bootstrap": {
            "samples": samples,
            "confidence_level": confidence_level,
        },
        "metrics": metrics,
    }
    canonical = json.dumps(
        normalized_without_hash,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return {
        "schema_version": 1,
        "bootstrap": {
            "samples": samples,
            "confidence_level": confidence_level,
        },
        "metrics": metrics,
        "policy_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def _parse_direction(value: object, label: str) -> MetricDirection:
    if value == "maximize":
        return "maximize"
    if value == "minimize":
        return "minimize"
    raise ValueError(f"{label} must be 'maximize' or 'minimize'.")


def _threshold_status(
    *,
    minimum_improvement: float,
    maximum_regression: float,
    lower: float,
    upper: float,
) -> GateStatus:
    if lower >= minimum_improvement:
        return "PASS"
    if upper < -maximum_regression:
        return "FAIL"
    return "INCONCLUSIVE"


def _evaluate_metric(
    rule: MetricRule, values: Mapping[str, float], name: str
) -> MetricDecision:
    lower = values.get("effect.ci_lower")
    upper = values.get("effect.ci_upper")
    if (
        isinstance(lower, bool)
        or isinstance(upper, bool)
        or not isinstance(lower, (int, float))
        or not isinstance(upper, (int, float))
        or not math.isfinite(lower)
        or not math.isfinite(upper)
        or lower > upper
    ):
        raise ValueError(f"Metric {name} has invalid effect interval bounds.")

    direction = rule["direction"]
    # Upstream comparison intervals are already direction-aligned (positive = better),
    # so both directions apply the same threshold rule after exhaustive dispatch.
    match direction:
        case "maximize":
            status = _threshold_status(
                minimum_improvement=rule["minimum_improvement"],
                maximum_regression=rule["maximum_regression"],
                lower=float(lower),
                upper=float(upper),
            )
        case "minimize":
            status = _threshold_status(
                minimum_improvement=rule["minimum_improvement"],
                maximum_regression=rule["maximum_regression"],
                lower=float(lower),
                upper=float(upper),
            )
        case _:
            assert_never(direction)

    return {
        "status": status,
        "direction": direction,
        "minimum_improvement": rule["minimum_improvement"],
        "maximum_regression": rule["maximum_regression"],
        "effect_ci_lower": float(lower),
        "effect_ci_upper": float(upper),
    }


def _aggregate_status(results: Mapping[str, MetricDecision]) -> GateStatus:
    overall: GateStatus = "PASS"
    for decision in results.values():
        status = decision["status"]
        match status:
            case "FAIL":
                return "FAIL"
            case "INCONCLUSIVE":
                overall = "INCONCLUSIVE"
            case "PASS":
                pass
            case _:
                assert_never(status)
    return overall


def evaluate_promotion_gate(
    policy: PromotionPolicy,
    comparison: Mapping[str, Mapping[str, float]],
) -> PromotionDecision:
    """Apply policy thresholds to direction-aligned bootstrap intervals."""
    rules = policy["metrics"]
    expected = set(rules)
    observed = set(comparison)
    if expected != observed:
        raise ValueError(
            "Promotion policy metrics must exactly match comparison metrics; "
            f"missing={sorted(observed - expected)}, "
            f"unexpected={sorted(expected - observed)}."
        )

    metric_results: dict[str, MetricDecision] = {
        name: _evaluate_metric(rules[name], comparison[name], name)
        for name in sorted(rules)
    }
    return {
        "status": _aggregate_status(metric_results),
        "policy_sha256": policy["policy_sha256"],
        "metrics": metric_results,
    }
