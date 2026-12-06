from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from deepwiki_bench.langfuse_export import _configure_langfuse_environment, _export_data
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


if __name__ == "__main__":
    unittest.main()
