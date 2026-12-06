from __future__ import annotations

import os
import unittest
from contextlib import nullcontext
from types import ModuleType
from unittest.mock import patch

from deepwiki_bench.langfuse_export import (
    _bootstrap_median_delta_interval,
    _percentile,
    _collect_metric_directions,
    _comparison_data,
    _configure_langfuse_environment,
    _export_data,
    _export_replicate_comparison_data,
    _replicate_comparison_data,
    _stability_data,
)
from deepwiki_bench.results_models import RunRecord


class LangfuseBenchmarkExportTests(unittest.TestCase):
    def make_run(self) -> RunRecord:
        return RunRecord.model_validate(
            {
                "run_id": "2026-12-06T1600Z",
                "created_at": "2026-12-06T16:00:00Z",
                "repo": {
                    "name": "private-repository",
                    "relative_path": "C:/work/private-repository",
                    "revision": "private-commit",
                },
                "campaign": "retrieval-study",
                "experiment": "ranker-comparison",
                "variant": "ranker-b",
                "recipe": {"name": "cached-retrieval", "private_config": "secret"},
                "input": {"files": 24, "queries": 5},
                "code": {"bench_revision": "bench-rev", "code_digest": "private-digest"},
                "nodes": [
                    {"node_id": "retrieve", "kind": "retrieve", "metrics": {"recall@5": 0.8}},
                    {"node_id": "rank", "kind": "rank", "metrics": {"mrr": 0.75}},
                ],
                "headline": {"metric": "retrieve.recall@5", "value": 0.8},
                "usage": {"cost_usd": 2.5},
                "artifacts": {"artifact_uri": "file:///private/path", "workflow_manifest_sha256": "private-hash"},
                "notes": "private note and query text",
            }
        )

    def test_export_allowlist_and_score_ids_are_stable(self) -> None:
        run = self.make_run()
        first = _export_data(run)
        second = _export_data(run)
        trace_id, session_id, metadata, scores = first

        self.assertEqual(trace_id, second[0])
        self.assertEqual(scores, second[3])
        self.assertEqual(session_id, "bench:retrieval-study:ranker-comparison")
        self.assertEqual(
            {score["name"]: score["value"] for score in scores},
            {"retrieve.recall@5": 0.8, "rank.mrr": 0.75},
        )
        serialized = repr(metadata) + repr(scores)
        for private_value in (
            "private-repository",
            "private-commit",
            "private_config",
            "private-digest",
            "private note",
            "private/path",
            "cost_usd",
        ):
            self.assertNotIn(private_value, serialized)

    def test_non_loopback_endpoint_requires_explicit_opt_in(self) -> None:
        with (
            patch.dict(
                "os.environ",
                {"LANGFUSE_BASE_URL": "https://langfuse.example"},
                clear=True,
            ),
            self.assertRaisesRegex(ValueError, "--allow-remote"),
        ):
            _configure_langfuse_environment(allow_remote=False)

    def test_loopback_endpoint_uses_local_placeholder_keys(self) -> None:
        with patch.dict(
            "os.environ", {"LANGFUSE_BASE_URL": "http://localhost:3000"}, clear=True
        ):
            _configure_langfuse_environment(allow_remote=False)
            self.assertEqual(os.environ["LANGFUSE_PUBLIC_KEY"], "pk-lf-local")
            self.assertEqual(os.environ["LANGFUSE_SECRET_KEY"], "sk-lf-local")

    def comparison_candidate(self, baseline: RunRecord) -> RunRecord:
        return baseline.model_copy(
            update={
                "run_id": "2026-12-06T1700Z",
                "variant": "ranker-c",
                "nodes": (
                    baseline.nodes[0].model_copy(
                        update={"metrics": {"recall@5": 0.85}}
                    ),
                    baseline.nodes[1].model_copy(
                        update={"metrics": {"mrr": 0.70}}
                    ),
                ),
            }
        )

    def test_comparison_exports_stable_candidate_minus_baseline_deltas(self) -> None:
        baseline = self.make_run()
        candidate = self.comparison_candidate(baseline)

        first = _comparison_data(baseline, candidate)
        second = _comparison_data(baseline, candidate)
        trace_id, session_id, metadata, scores, comparison = first

        self.assertEqual(trace_id, second[0])
        self.assertEqual(scores, second[3])
        self.assertEqual(session_id, "bench:retrieval-study:ranker-comparison")
        self.assertEqual(metadata["baseline_variant"], "ranker-b")
        self.assertEqual(metadata["candidate_variant"], "ranker-c")
        self.assertAlmostEqual(comparison["retrieve.recall@5"]["delta"], 0.05)
        self.assertAlmostEqual(comparison["rank.mrr"]["delta"], -0.05)
        self.assertEqual(
            {score["name"] for score in scores},
            {"delta.retrieve.recall@5", "delta.rank.mrr"},
        )
        score_values = {score["name"]: score["value"] for score in scores}
        self.assertAlmostEqual(score_values["delta.retrieve.recall@5"], 0.05)
        self.assertAlmostEqual(score_values["delta.rank.mrr"], -0.05)

        serialized = repr(metadata) + repr(scores) + repr(comparison)
        for private_value in (
            "private-repository",
            "private-commit",
            "private_config",
            "private-digest",
            "private note",
            "private/path",
            "cost_usd",
        ):
            self.assertNotIn(private_value, serialized)

    def test_comparison_rejects_incompatible_run_records(self) -> None:
        baseline = self.make_run()
        candidate = self.comparison_candidate(baseline)

        with self.assertRaisesRegex(ValueError, "different run IDs"):
            _comparison_data(baseline, baseline)

        with self.assertRaisesRegex(ValueError, "same campaign and experiment"):
            _comparison_data(
                baseline, candidate.model_copy(update={"experiment": "other-study"})
            )

        changed_metrics = candidate.model_copy(
            update={
                "nodes": (
                    candidate.nodes[0],
                    candidate.nodes[1].model_copy(
                        update={"metrics": {"precision": 0.9}}
                    ),
                )
            }
        )
        with self.assertRaisesRegex(ValueError, "Metric sets differ"):
            _comparison_data(baseline, changed_metrics)

    def test_comparison_rejects_different_repository(self) -> None:
        baseline = self.make_run()
        candidate = self.comparison_candidate(baseline)
        other_repo = candidate.repo.model_copy(update={"name": "different-repo"})

        with self.assertRaisesRegex(ValueError, "same repository"):
            _comparison_data(baseline, candidate.model_copy(update={"repo": other_repo}))

    def test_comparison_rejects_non_finite_delta(self) -> None:
        baseline = self.make_run()
        candidate = self.comparison_candidate(baseline)
        baseline_nodes = (
            baseline.nodes[0].model_copy(update={"metrics": {"recall@5": -1e308}}),
            baseline.nodes[1],
        )
        candidate_nodes = (
            candidate.nodes[0].model_copy(update={"metrics": {"recall@5": 1e308}}),
            candidate.nodes[1],
        )
        extreme_baseline = baseline.model_copy(update={"nodes": baseline_nodes})
        extreme_candidate = candidate.model_copy(update={"nodes": candidate_nodes})

        with self.assertRaisesRegex(ValueError, "Non-finite metric delta"):
            _comparison_data(extreme_baseline, extreme_candidate)

    def replicate_run(
        self,
        run: RunRecord,
        run_id: str,
        recall: float,
        mrr: float,
        *,
        variant: str | None = None,
    ) -> RunRecord:
        return run.model_copy(
            update={
                "run_id": run_id,
                "variant": variant or run.variant,
                "nodes": (
                    run.nodes[0].model_copy(update={"metrics": {"recall@5": recall}}),
                    run.nodes[1].model_copy(update={"metrics": {"mrr": mrr}}),
                ),
            }
        )

    def test_stability_summarizes_replicates_with_order_independent_ids(self) -> None:
        template = self.make_run()
        runs = [
            self.replicate_run(template, "replicate-1", 0.7, 0.65),
            self.replicate_run(template, "replicate-2", 0.8, 0.75),
            self.replicate_run(template, "replicate-3", 0.9, 0.8),
        ]

        result = _stability_data(runs)
        reversed_result = _stability_data(list(reversed(runs)))
        trace_id, session_id, metadata, scores, summary = result

        self.assertEqual(trace_id, reversed_result[0])
        self.assertEqual(scores, reversed_result[3])
        self.assertEqual(session_id, "bench:retrieval-study:ranker-comparison")
        self.assertEqual(metadata["run_ids"], ["replicate-1", "replicate-2", "replicate-3"])
        self.assertEqual(metadata["replicate_count"], 3)
        self.assertAlmostEqual(summary["retrieve.recall@5"]["median"], 0.8)
        self.assertAlmostEqual(summary["retrieve.recall@5"]["mad"], 0.1)
        self.assertAlmostEqual(summary["retrieve.recall@5"]["range"], 0.2)
        self.assertAlmostEqual(summary["rank.mrr"]["median"], 0.75)
        self.assertAlmostEqual(summary["rank.mrr"]["mad"], 0.05)
        self.assertAlmostEqual(summary["rank.mrr"]["range"], 0.15)
        self.assertEqual(len(scores), 6)

        serialized = repr(metadata) + repr(scores) + repr(summary)
        for private_value in (
            "private-repository",
            "private-commit",
            "private_config",
            "private-digest",
            "private note",
            "private/path",
            "cost_usd",
        ):
            self.assertNotIn(private_value, serialized)

    def test_stability_rejects_incompatible_replicates(self) -> None:
        template = self.make_run()
        first = self.replicate_run(template, "replicate-1", 0.7, 0.65)
        second = self.replicate_run(template, "replicate-2", 0.8, 0.75)

        with self.assertRaisesRegex(ValueError, "At least two runs"):
            _stability_data([first])
        with self.assertRaisesRegex(ValueError, "distinct run IDs"):
            _stability_data([first, first])
        with self.assertRaisesRegex(ValueError, "same variant"):
            _stability_data(
                [first, self.replicate_run(template, "replicate-2", 0.8, 0.75, variant="ranker-c")]
            )
        with self.assertRaisesRegex(ValueError, "same repository"):
            other_repo = second.model_copy(
                update={"repo": second.repo.model_copy(update={"name": "other-repo"})}
            )
            _stability_data([first, other_repo])
        with self.assertRaisesRegex(ValueError, "Metric sets differ"):
            changed_metrics = second.model_copy(
                update={
                    "nodes": (
                        second.nodes[0],
                        second.nodes[1].model_copy(update={"metrics": {"precision": 0.9}}),
                    )
                }
            )
            _stability_data([first, changed_metrics])
        with self.assertRaisesRegex(ValueError, "same campaign and experiment"):
            _stability_data([first, second.model_copy(update={"campaign": "other-study"})])
        with self.assertRaisesRegex(ValueError, "same campaign and experiment"):
            _stability_data([first, second.model_copy(update={"experiment": "other-study"})])


    def test_stability_rejects_non_finite_aggregate_statistics(self) -> None:
        template = self.make_run()
        runs = [
            self.replicate_run(template, "replicate-1", -1e308, 0.65),
            self.replicate_run(template, "replicate-2", 1e308, 0.75),
            self.replicate_run(template, "replicate-3", 0.0, 0.8),
        ]
        with self.assertRaisesRegex(ValueError, "Non-finite stability summary"):
            _stability_data(runs)
    def test_replicate_comparison_reports_median_delta_and_spread(self) -> None:
        template = self.make_run()
        baseline = [
            self.replicate_run(template, "baseline-1", 0.7, 0.65),
            self.replicate_run(template, "baseline-2", 0.8, 0.75),
            self.replicate_run(template, "baseline-3", 0.9, 0.8),
        ]
        candidate = [
            self.replicate_run(
                template, "candidate-1", 0.8, 0.7, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-2", 0.9, 0.8, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-3", 1.0, 0.85, variant="ranker-c"
            ),
        ]

        result = _replicate_comparison_data(baseline, candidate)
        reordered = _replicate_comparison_data(
            list(reversed(baseline)), list(reversed(candidate))
        )
        trace_id, session_id, metadata, scores, comparison = result

        self.assertEqual(trace_id, reordered[0])
        self.assertEqual(scores, reordered[3])
        self.assertEqual(session_id, "bench:retrieval-study:ranker-comparison")
        self.assertEqual(metadata["baseline_variant"], "ranker-b")
        self.assertEqual(metadata["candidate_variant"], "ranker-c")
        self.assertEqual(metadata["baseline_replicate_count"], 3)
        self.assertEqual(metadata["candidate_replicate_count"], 3)
        self.assertAlmostEqual(comparison["retrieve.recall@5"]["delta.median"], 0.1)
        self.assertAlmostEqual(comparison["retrieve.recall@5"]["baseline.mad"], 0.1)
        self.assertAlmostEqual(comparison["retrieve.recall@5"]["candidate.mad"], 0.1)
        self.assertAlmostEqual(comparison["retrieve.recall@5"]["baseline.range"], 0.2)
        self.assertAlmostEqual(comparison["retrieve.recall@5"]["candidate.range"], 0.2)
        self.assertAlmostEqual(comparison["rank.mrr"]["delta.median"], 0.05)
        self.assertEqual(len(scores), 10)
        self.assertEqual(
            {score["name"] for score in scores if score["name"].startswith("delta.")},
            {"delta.median.retrieve.recall@5", "delta.median.rank.mrr"},
        )

        serialized = repr(metadata) + repr(scores) + repr(comparison)
        for private_value in (
            "private-repository",
            "private-commit",
            "private_config",
            "private-digest",
            "private note",
            "private/path",
            "cost_usd",
        ):
            self.assertNotIn(private_value, serialized)

    def test_replicate_comparison_rejects_incompatible_cohorts(self) -> None:
        template = self.make_run()
        baseline = [
            self.replicate_run(template, "baseline-1", 0.7, 0.65),
            self.replicate_run(template, "baseline-2", 0.8, 0.75),
        ]
        candidate = [
            self.replicate_run(
                template, "candidate-1", 0.8, 0.7, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-2", 0.9, 0.8, variant="ranker-c"
            ),
        ]
        with self.assertRaisesRegex(ValueError, "At least two runs"):
            _replicate_comparison_data(baseline[:1], candidate)
        with self.assertRaisesRegex(ValueError, "unique across both cohorts"):
            _replicate_comparison_data(baseline, [baseline[0], candidate[1]])
        with self.assertRaisesRegex(ValueError, "different variants"):
            _replicate_comparison_data(baseline, [
                run.model_copy(update={"variant": "ranker-b"}) for run in candidate
            ])
        with self.assertRaisesRegex(ValueError, "same campaign and experiment"):
            _replicate_comparison_data(
                baseline,
                [run.model_copy(update={"campaign": "other"}) for run in candidate],
            )
        with self.assertRaisesRegex(ValueError, "same repository"):
            other_repo = [
                run.model_copy(
                    update={"repo": run.repo.model_copy(update={"name": "other-repo"})}
                )
                for run in candidate
            ]
            _replicate_comparison_data(baseline, other_repo)
        with self.assertRaisesRegex(ValueError, "Metric sets differ"):
            changed_metrics = [
                run.model_copy(
                    update={
                        "nodes": (
                            run.nodes[0],
                            run.nodes[1].model_copy(
                                update={"metrics": {"precision": 0.9}}
                            ),
                        )
                    }
                )
                for run in candidate
            ]
            _replicate_comparison_data(baseline, changed_metrics)

    def test_replicate_comparison_rejects_non_finite_median_delta(self) -> None:
        template = self.make_run()
        baseline = [
            self.replicate_run(template, "baseline-1", -1e308, 0.65),
            self.replicate_run(template, "baseline-2", -1e308, 0.7),
            self.replicate_run(template, "baseline-3", -1e308, 0.75),
        ]
        candidate = [
            self.replicate_run(
                template, "candidate-1", 1e308, 0.7, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-2", 1e308, 0.75, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-3", 1e308, 0.8, variant="ranker-c"
            ),
        ]
        with self.assertRaisesRegex(ValueError, "Non-finite median delta"):
            _replicate_comparison_data(baseline, candidate)


    def test_metric_directions_add_opt_in_oriented_effect_scores(self) -> None:
        template = self.make_run()
        baseline = [
            self.replicate_run(template, "baseline-1", 0.7, 0.65),
            self.replicate_run(template, "baseline-2", 0.8, 0.75),
            self.replicate_run(template, "baseline-3", 0.9, 0.8),
        ]
        candidate = [
            self.replicate_run(
                template, "candidate-1", 0.8, 0.7, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-2", 0.9, 0.8, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-3", 1.0, 0.85, variant="ranker-c"
            ),
        ]
        directions = {
            "retrieve.recall@5": "maximize",
            "rank.mrr": "minimize",
        }
        raw = _replicate_comparison_data(baseline, candidate)
        oriented = _replicate_comparison_data(
            baseline, candidate, directions
        )
        reordered = _replicate_comparison_data(
            list(reversed(baseline)),
            list(reversed(candidate)),
            dict(reversed(list(directions.items()))),
        )
        trace_id, _, metadata, scores, comparison = oriented
        score_values = {score["name"]: score["value"] for score in scores}

        self.assertNotEqual(trace_id, raw[0])
        self.assertEqual(trace_id, reordered[0])
        self.assertEqual(scores, reordered[3])
        self.assertEqual(metadata["metric_directions"], directions)
        self.assertAlmostEqual(
            comparison["retrieve.recall@5"]["delta.median"], 0.1
        )
        self.assertAlmostEqual(
            comparison["retrieve.recall@5"]["effect"], 0.1
        )
        self.assertAlmostEqual(comparison["rank.mrr"]["delta.median"], 0.05)
        self.assertAlmostEqual(comparison["rank.mrr"]["effect"], -0.05)
        self.assertAlmostEqual(score_values["effect.retrieve.recall@5"], 0.1)
        self.assertAlmostEqual(score_values["effect.rank.mrr"], -0.05)
        self.assertEqual(len(scores), 12)

    def test_bootstrap_intervals_are_deterministic_and_directional(self) -> None:
        template = self.make_run()
        baseline = [
            self.replicate_run(template, "baseline-1", 0.7, 0.8),
            self.replicate_run(template, "baseline-2", 0.8, 0.85),
            self.replicate_run(template, "baseline-3", 0.9, 0.9),
        ]
        candidate = [
            self.replicate_run(
                template, "candidate-1", 0.8, 0.7, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-2", 0.9, 0.75, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-3", 1.0, 0.8, variant="ranker-c"
            ),
        ]
        directions = {
            "retrieve.recall@5": "maximize",
            "rank.mrr": "minimize",
        }
        disabled = _replicate_comparison_data(
            baseline, candidate, directions
        )
        bootstrapped = _replicate_comparison_data(
            baseline,
            candidate,
            directions,
            bootstrap_samples=2_000,
            confidence_level=0.9,
        )
        reordered = _replicate_comparison_data(
            list(reversed(baseline)),
            list(reversed(candidate)),
            directions,
            bootstrap_samples=2_000,
            confidence_level=0.9,
        )
        different_config = _replicate_comparison_data(
            baseline,
            candidate,
            directions,
            bootstrap_samples=1_000,
            confidence_level=0.9,
        )
        different_level = _replicate_comparison_data(
            baseline,
            candidate,
            directions,
            bootstrap_samples=2_000,
            confidence_level=0.95,
        )
        opposite_directions = {
            "retrieve.recall@5": "minimize",
            "rank.mrr": "maximize",
        }
        opposite = _replicate_comparison_data(
            baseline,
            candidate,
            opposite_directions,
            bootstrap_samples=2_000,
            confidence_level=0.9,
        )
        _, _, metadata, scores, comparison = bootstrapped
        recall = comparison["retrieve.recall@5"]
        mrr = comparison["rank.mrr"]

        self.assertNotEqual(disabled[0], bootstrapped[0])
        self.assertNotEqual(bootstrapped[0], different_level[0])
        self.assertNotEqual(bootstrapped[0], different_config[0])
        self.assertEqual(bootstrapped[0], reordered[0])
        self.assertEqual(scores, reordered[3])
        for metric_name in comparison:
            self.assertEqual(
                comparison[metric_name]["delta.median.ci_lower"],
                opposite[4][metric_name]["delta.median.ci_lower"],
            )
            self.assertEqual(
                comparison[metric_name]["delta.median.ci_upper"],
                opposite[4][metric_name]["delta.median.ci_upper"],
            )
        self.assertEqual(len(disabled[3]), 12)
        self.assertEqual(len(scores), 20)
        self.assertEqual(metadata["bootstrap"]["samples"], 2_000)
        self.assertEqual(metadata["bootstrap"]["confidence_level"], 0.9)
        self.assertLessEqual(
            recall["delta.median.ci_lower"], recall["delta.median.ci_upper"]
        )
        self.assertEqual(
            recall["effect.ci_lower"], recall["delta.median.ci_lower"]
        )
        self.assertEqual(
            recall["effect.ci_upper"], recall["delta.median.ci_upper"]
        )
        self.assertEqual(mrr["effect.ci_lower"], -mrr["delta.median.ci_upper"])
        self.assertEqual(mrr["effect.ci_upper"], -mrr["delta.median.ci_lower"])
        self.assertFalse(
            any("ci_" in score["name"] for score in disabled[3])
        )
        self.assertEqual(_percentile([1.0, 2.0, 2.0, 3.0], 0.25), 1.75)
        self.assertEqual(_percentile([1.0, 2.0, 2.0, 3.0], 0.75), 2.25)
        self.assertEqual(
            _bootstrap_median_delta_interval(
                [1.0, 1.0, 1.0],
                [3.0, 3.0],
                samples=500,
                confidence_level=0.95,
                seed_material="constant-shift",
            ),
            (2.0, 2.0),
        )

    def test_bootstrap_configuration_rejects_invalid_values(self) -> None:
        template = self.make_run()
        baseline = [
            self.replicate_run(template, "baseline-1", 0.7, 0.65),
            self.replicate_run(template, "baseline-2", 0.8, 0.75),
        ]
        candidate = [
            self.replicate_run(
                template, "candidate-1", 0.8, 0.7, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-2", 0.9, 0.8, variant="ranker-c"
            ),
        ]
        for samples in (-1, 99, 50_001):
            with self.subTest(samples=samples), self.assertRaisesRegex(
                ValueError, "Bootstrap samples"
            ):
                _replicate_comparison_data(
                    baseline, candidate, bootstrap_samples=samples
                )
        for level in (0.0, 1.0, float("nan")):
            with self.subTest(level=level), self.assertRaisesRegex(
                ValueError, "Confidence level"
            ):
                _replicate_comparison_data(
                    baseline,
                    candidate,
                    bootstrap_samples=100,
                    confidence_level=level,
                )

        with self.assertRaisesRegex(
            ValueError, "--confidence-level requires --bootstrap-samples"
        ):
            _replicate_comparison_data(
                baseline, candidate, confidence_level=0.9
            )

    def test_metric_direction_declarations_reject_invalid_targets(self) -> None:
        with self.assertRaisesRegex(ValueError, "more than once"):
            _collect_metric_directions(
                ["retrieve.recall@5"], ["retrieve.recall@5"]
            )

        template = self.make_run()
        baseline = [
            self.replicate_run(template, "baseline-1", 0.7, 0.65),
            self.replicate_run(template, "baseline-2", 0.8, 0.75),
        ]
        candidate = [
            self.replicate_run(
                template, "candidate-1", 0.8, 0.7, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-2", 0.9, 0.8, variant="ranker-c"
            ),
        ]
        with self.assertRaisesRegex(ValueError, "Unknown metric direction"):
            _replicate_comparison_data(
                baseline, candidate, {"missing.metric": "maximize"}
            )
        with self.assertRaisesRegex(ValueError, "maximize.*minimize"):
            _replicate_comparison_data(
                baseline, candidate, {"retrieve.recall@5": "higher"}
            )


    def test_question_set_status_is_privacy_bounded_and_strictly_enforceable(self) -> None:
        template = self.make_run()

        def with_digest(run: RunRecord, digest: str | None) -> RunRecord:
            return run.model_copy(
                update={
                    "input": run.input.model_copy(
                        update={"questions_digest": digest}
                    )
                }
            )

        baseline = [
            self.replicate_run(template, "baseline-1", 0.7, 0.65),
            self.replicate_run(template, "baseline-2", 0.8, 0.75),
        ]
        candidate = [
            self.replicate_run(
                template, "candidate-1", 0.8, 0.7, variant="ranker-c"
            ),
            self.replicate_run(
                template, "candidate-2", 0.9, 0.8, variant="ranker-c"
            ),
        ]
        plain = _replicate_comparison_data(baseline, candidate)
        matched_runs = [
            with_digest(run, "private-questions-fingerprint")
            for run in baseline + candidate
        ]
        matched = _replicate_comparison_data(
            matched_runs[:2],
            matched_runs[2:],
        )
        strict_matched = _replicate_comparison_data(
            matched_runs[:2],
            matched_runs[2:],
            require_matched_questions=True,
        )
        self.assertEqual(matched[0], plain[0])
        self.assertEqual(matched[3], plain[3])
        self.assertEqual(strict_matched[0], matched[0])
        self.assertEqual(matched[2]["question_set_status"], "matched")
        self.assertNotIn(
            "private-questions-fingerprint",
            repr(matched[2]) + repr(matched[3]) + repr(matched[4]),
        )

        mismatch_baseline = [
            with_digest(run, "private-questions-fingerprint")
            for run in baseline
        ]
        mismatch_runs = [
            with_digest(run, "different-private-fingerprint")
            for run in candidate
        ]
        mismatch = _replicate_comparison_data(mismatch_baseline, mismatch_runs)
        self.assertEqual(mismatch[2]["question_set_status"], "mismatch")
        with self.assertRaisesRegex(ValueError, "not fully matched"):
            _replicate_comparison_data(
                mismatch_baseline,
                mismatch_runs,
                require_matched_questions=True,
            )

        incomplete_baseline = [
            with_digest(run, "private-questions-fingerprint")
            for run in baseline
        ]
        incomplete_runs = [
            with_digest(candidate[0], "private-questions-fingerprint"),
            with_digest(candidate[1], None),
        ]
        incomplete = _replicate_comparison_data(
            incomplete_baseline, incomplete_runs
        )
        self.assertEqual(incomplete[2]["question_set_status"], "unverified")
        with self.assertRaisesRegex(ValueError, "not fully matched"):
            _replicate_comparison_data(
                incomplete_baseline,
                incomplete_runs,
                require_matched_questions=True,
            )


    def test_question_set_status_is_attached_without_digest(self) -> None:
        template = self.make_run()

        def with_digest(run: RunRecord) -> RunRecord:
            return run.model_copy(
                update={
                    "input": run.input.model_copy(
                        update={"questions_digest": "private-question-digest"}
                    )
                }
            )

        baseline = [
            with_digest(
                self.replicate_run(template, "baseline-1", 0.7, 0.65)
            ),
            with_digest(
                self.replicate_run(template, "baseline-2", 0.8, 0.75)
            ),
        ]
        candidate = [
            with_digest(
                self.replicate_run(
                    template, "candidate-1", 0.8, 0.7, variant="ranker-c"
                )
            ),
            with_digest(
                self.replicate_run(
                    template, "candidate-2", 0.9, 0.8, variant="ranker-c"
                )
            ),
        ]

        class FakeObservation:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def update(self, *, output):
                self.output = output

        class FakeLangfuse:
            def __init__(self) -> None:
                self.scores = []

            def start_as_current_observation(self, **kwargs):
                self.metadata = kwargs["metadata"]
                self.observation = FakeObservation()
                return self.observation

            def create_score(self, **kwargs):
                self.scores.append(kwargs)

            def flush(self) -> None:
                pass

        langfuse_module = ModuleType("langfuse")

        def propagate_attributes(**_kwargs):
            return nullcontext()

        langfuse_module.propagate_attributes = propagate_attributes
        fake_client = FakeLangfuse()
        with patch.dict("sys.modules", {"langfuse": langfuse_module}):
            _export_replicate_comparison_data(
                _replicate_comparison_data(
                    baseline, candidate, bootstrap_samples=100
                ),
                fake_client,
            )

        exported = repr(fake_client.metadata) + repr(fake_client.observation.output)
        self.assertEqual(fake_client.metadata["question_set_status"], "matched")
        self.assertEqual(
            fake_client.observation.output["question_set_status"], "matched"
        )
        self.assertEqual(fake_client.metadata["bootstrap"]["samples"], 100)
        self.assertEqual(
            fake_client.observation.output["uncertainty_definition"]["method"],
            "independent_percentile_bootstrap",
        )
        self.assertNotIn("private-question-digest", exported)


if __name__ == "__main__":
    unittest.main()
