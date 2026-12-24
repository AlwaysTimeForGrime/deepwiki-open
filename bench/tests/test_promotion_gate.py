from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cerberus_bench.promotion_gate import (
    PromotionPolicy,
    evaluate_promotion_gate,
    load_promotion_policy,
)

MetricRuleDocument = dict[str, object]


def policy_document(
    metrics: dict[str, MetricRuleDocument] | None = None,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "bootstrap": {"samples": 1000, "confidence_level": 0.95},
        "metrics": metrics
        or {
            "quality": {
                "direction": "maximize",
                "minimum_improvement": 0.02,
                "maximum_regression": 0.01,
            }
        },
    }


def load_document(document: str) -> PromotionPolicy:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "policy.json"
        _ = path.write_text(document, encoding="utf-8")
        return load_promotion_policy(path)


class PromotionPolicyTests(unittest.TestCase):
    def test_policy_hash_is_canonical_and_metric_order_independent(self) -> None:
        metrics: dict[str, MetricRuleDocument] = {
            "z.metric": {
                "direction": "minimize",
                "minimum_improvement": 0.0,
                "maximum_regression": 0.02,
            },
            "a.metric": {
                "direction": "maximize",
                "minimum_improvement": 0.01,
                "maximum_regression": 0.0,
            },
        }
        first = policy_document(metrics)
        second = {
            "metrics": dict(reversed(list(metrics.items()))),
            "bootstrap": {"confidence_level": 0.95, "samples": 1000},
            "schema_version": 1,
        }

        loaded_first = load_document(json.dumps(first))
        loaded_second = load_document(json.dumps(second))

        self.assertEqual(
            loaded_first["policy_sha256"], loaded_second["policy_sha256"]
        )
        self.assertEqual(list(loaded_first["metrics"]), ["a.metric", "z.metric"])

    def test_policy_rejects_duplicate_unknown_and_malformed_fields(self) -> None:
        base_rule: MetricRuleDocument = {
            "direction": "maximize",
            "minimum_improvement": 0.02,
            "maximum_regression": 0.01,
        }
        unknown_root = policy_document()
        unknown_root["unknown"] = True
        invalid_samples = policy_document()
        invalid_samples["bootstrap"] = {
            "samples": True,
            "confidence_level": 0.95,
        }
        short_samples = policy_document()
        short_samples["bootstrap"] = {"samples": 99, "confidence_level": 0.95}
        invalid_level = policy_document()
        invalid_level["bootstrap"] = {"samples": 1000, "confidence_level": 1}
        cases = [
            (
                """{"schema_version":1,"schema_version":1,"bootstrap":{
                "samples":1000,"confidence_level":0.95},"metrics":{}}""",
                "Duplicate JSON policy key",
            ),
            (json.dumps(unknown_root), "unexpected"),
            (json.dumps(invalid_samples), "bootstrap.samples must be an integer"),
            (json.dumps(short_samples), "between 100 and 50000"),
            (json.dumps(invalid_level), "strictly between 0 and 1"),
            (
                json.dumps(
                    policy_document({"quality": {**base_rule, "extra": 1}})
                ),
                "unexpected",
            ),
            (
                json.dumps(
                    policy_document(
                        {"quality": {**base_rule, "minimum_improvement": True}}
                    )
                ),
                "finite number",
            ),
            (
                json.dumps(
                    policy_document(
                        {"quality": {**base_rule, "maximum_regression": -0.1}}
                    )
                ),
                "nonnegative",
            ),
            (
                json.dumps(
                    policy_document(
                        {"quality": {**base_rule, "direction": ["maximize"]}}
                    )
                ),
                "direction must be",
            ),
            (
                """{"schema_version":1,"bootstrap":{"samples":1000,
                "confidence_level":0.95},"metrics":{"quality":{
                "direction":"maximize","minimum_improvement":NaN,
                "maximum_regression":0}}}""",
                "Non-finite JSON number",
            ),
        ]
        for document, expected_error in cases:
            with self.subTest(expected_error=expected_error):
                with self.assertRaisesRegex(ValueError, expected_error) as raised:
                    _ = load_document(document)
                self.assertIsNotNone(raised.exception)

    def test_gate_applies_thresholds_and_aggregate_precedence(self) -> None:
        policy = load_document(
            json.dumps(
                policy_document(
                    {
                        "passes": {
                            "direction": "maximize",
                            "minimum_improvement": 0.02,
                            "maximum_regression": 0.0,
                        },
                        "fails": {
                            "direction": "minimize",
                            "minimum_improvement": 0.01,
                            "maximum_regression": 0.01,
                        },
                        "uncertain": {
                            "direction": "maximize",
                            "minimum_improvement": 0.02,
                            "maximum_regression": 0.0,
                        },
                    }
                )
            )
        )
        decision = evaluate_promotion_gate(
            policy,
            {
                "passes": {"effect.ci_lower": 0.02, "effect.ci_upper": 0.05},
                "fails": {"effect.ci_lower": -0.04, "effect.ci_upper": -0.02},
                "uncertain": {"effect.ci_lower": 0.0, "effect.ci_upper": 0.03},
            },
        )
        self.assertEqual(decision["status"], "FAIL")
        self.assertEqual(
            {name: result["status"] for name, result in decision["metrics"].items()},
            {"passes": "PASS", "fails": "FAIL", "uncertain": "INCONCLUSIVE"},
        )

    def test_gate_boundaries_and_inconclusive_aggregate(self) -> None:
        policy = load_document(
            json.dumps(
                policy_document(
                    {
                        "boundary": {
                            "direction": "maximize",
                            "minimum_improvement": 0.02,
                            "maximum_regression": 0.01,
                        },
                        "regression_boundary": {
                            "direction": "maximize",
                            "minimum_improvement": 0.0,
                            "maximum_regression": 0.01,
                        },
                    }
                )
            )
        )
        decision = evaluate_promotion_gate(
            policy,
            {
                "boundary": {"effect.ci_lower": 0.02, "effect.ci_upper": 0.02},
                "regression_boundary": {
                    "effect.ci_lower": -0.03,
                    "effect.ci_upper": -0.01,
                },
            },
        )
        self.assertEqual(decision["metrics"]["boundary"]["status"], "PASS")
        self.assertEqual(
            decision["metrics"]["regression_boundary"]["status"],
            "INCONCLUSIVE",
        )
        self.assertEqual(decision["status"], "INCONCLUSIVE")

    def test_gate_rejects_metric_set_and_interval_mismatches(self) -> None:
        policy = load_document(json.dumps(policy_document()))
        with self.assertRaisesRegex(ValueError, "exactly match") as raised:
            _ = evaluate_promotion_gate(policy, {})
        self.assertIsNotNone(raised.exception)
        with self.assertRaisesRegex(ValueError, "invalid effect interval") as raised:
            _ = evaluate_promotion_gate(
                policy,
                {"quality": {"effect.ci_lower": 0.2, "effect.ci_upper": 0.1}},
            )
        self.assertIsNotNone(raised.exception)
        with self.assertRaisesRegex(ValueError, "invalid effect interval") as raised:
            _ = evaluate_promotion_gate(
                policy,
                {"quality": {"effect.ci_lower": 0.1}},
            )
        self.assertIsNotNone(raised.exception)

    def test_gate_covers_both_directions_all_statuses_and_mixed_aggregates(
        self,
    ) -> None:
        for direction in ("maximize", "minimize"):
            policy = load_document(
                json.dumps(
                    policy_document(
                        {
                            "m": {
                                "direction": direction,
                                "minimum_improvement": 0.02,
                                "maximum_regression": 0.01,
                            }
                        }
                    )
                )
            )
            cases = [
                ("PASS", {"effect.ci_lower": 0.02, "effect.ci_upper": 0.04}),
                (
                    "INCONCLUSIVE",
                    {"effect.ci_lower": -0.01, "effect.ci_upper": 0.05},
                ),
                ("FAIL", {"effect.ci_lower": -0.05, "effect.ci_upper": -0.02}),
            ]
            for expected_status, bounds in cases:
                with self.subTest(direction=direction, expected=expected_status):
                    decision = evaluate_promotion_gate(policy, {"m": bounds})
                    self.assertEqual(decision["status"], expected_status)
                    self.assertEqual(decision["metrics"]["m"]["status"], expected_status)
                    self.assertEqual(decision["metrics"]["m"]["direction"], direction)

        # All-PASS aggregate and FAIL+PASS (without INCONCLUSIVE) aggregate.
        pair_policy = load_document(
            json.dumps(
                policy_document(
                    {
                        "a": {
                            "direction": "maximize",
                            "minimum_improvement": 0.01,
                            "maximum_regression": 0.01,
                        },
                        "b": {
                            "direction": "minimize",
                            "minimum_improvement": 0.01,
                            "maximum_regression": 0.01,
                        },
                    }
                )
            )
        )
        all_pass = evaluate_promotion_gate(
            pair_policy,
            {
                "a": {"effect.ci_lower": 0.02, "effect.ci_upper": 0.04},
                "b": {"effect.ci_lower": 0.01, "effect.ci_upper": 0.03},
            },
        )
        self.assertEqual(all_pass["status"], "PASS")
        pass_and_fail = evaluate_promotion_gate(
            pair_policy,
            {
                "a": {"effect.ci_lower": 0.02, "effect.ci_upper": 0.04},
                "b": {"effect.ci_lower": -0.04, "effect.ci_upper": -0.02},
            },
        )
        self.assertEqual(pass_and_fail["status"], "FAIL")


if __name__ == "__main__":
    _ = unittest.main()
