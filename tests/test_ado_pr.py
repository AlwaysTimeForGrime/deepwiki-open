from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from ado_pr import AdoError, blocking_policy_failures, require_main_target


class BlockingPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pr = {
            "lastMergeSourceCommit": {"commitId": "source-sha"},
            "lastMergeTargetCommit": {"commitId": "target-sha"},
        }
        self.policy = {"id": 7, "type": {"displayName": "Build"}}
        self.evaluation = {
            "configuration": {"id": 7},
            "status": "approved",
            "context": {
                "buildId": 22,
                "buildIsNotCurrent": False,
                "lastMergeSourceCommitId": "source-sha",
                "lastMergeTargetCommitId": "target-sha",
            },
        }

    def test_current_approved_build_allows_completion(self) -> None:
        self.assertEqual(
            blocking_policy_failures([self.policy], [self.evaluation], self.pr), []
        )

    def test_missing_policy_evaluation_blocks_completion(self) -> None:
        failures = blocking_policy_failures([self.policy], [], self.pr)
        self.assertTrue(any("has no evaluation" in failure for failure in failures))

    def test_unapproved_policy_blocks_completion(self) -> None:
        evaluation = {**self.evaluation, "status": "running"}
        failures = blocking_policy_failures([self.policy], [evaluation], self.pr)
        self.assertTrue(any("is running" in failure for failure in failures))

    def test_stale_build_source_blocks_completion(self) -> None:
        evaluation = {
            **self.evaluation,
            "context": {
                **self.evaluation["context"],
                "lastMergeSourceCommitId": "old-source-sha",
            },
        }
        failures = blocking_policy_failures([self.policy], [evaluation], self.pr)
        self.assertTrue(any("current source SHA" in failure for failure in failures))

    def test_stale_build_target_blocks_completion(self) -> None:
        evaluation = {
            **self.evaluation,
            "context": {
                **self.evaluation["context"],
                "lastMergeTargetCommitId": "old-target-sha",
            },
        }
        failures = blocking_policy_failures([self.policy], [evaluation], self.pr)
        self.assertTrue(any("current target SHA" in failure for failure in failures))

    def test_other_target_branch_is_not_mergeable(self) -> None:
        with self.assertRaises(AdoError):
            require_main_target({"targetRefName": "refs/heads/release"})

    def test_missing_blocking_policy_fails_closed(self) -> None:
        failures = blocking_policy_failures([], [self.evaluation], self.pr)
        self.assertTrue(any("No enabled blocking policy" in failure for failure in failures))


if __name__ == "__main__":
    unittest.main()
