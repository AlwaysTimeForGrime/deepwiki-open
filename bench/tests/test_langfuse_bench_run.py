from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from deepwiki_bench.langfuse_export import (
    _comparison_data,
    _configure_langfuse_environment,
    _export_data,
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



if __name__ == "__main__":
    unittest.main()
