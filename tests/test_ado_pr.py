from __future__ import annotations

import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ado_pr import (
    AdoClient,
    AdoError,
    _git,
    _report_policy_progress,
    blocking_policy_failures,
    build_parser,
    complete_pr,
    create_pr,
    policy_wait_summary,
    preflight_main_sync,
    require_main_target,
    resolve_pr_id,
    ship_pr,
    sync_main,
)


class AdoClientCredentialTests(unittest.TestCase):
    @patch("ado_pr.Path.is_file", return_value=True)
    @patch(
        "ado_pr.dotenv_values",
        return_value={"AZURE_USERNAME": "file-user", "AZURE_PASSWORD": "file-pass"},  # betterleaks:allow
    )
    def test_process_environment_credentials_take_precedence(
        self, _dotenv_values: Mock, _is_file: Mock
    ) -> None:
        with patch.dict(
            "os.environ",
            {
                "AZURE_USERNAME": "environment-user",
                "AZURE_PASSWORD": "environment-pass",  # betterleaks:allow
                "LOCALAPPDATA": r"C:\Users\test\AppData\Local",
            },
        ):
            client = AdoClient()

        self.assertEqual(client._auth, '"environment-user:environment-pass"')


class AdoClientPolicyStateCacheTests(unittest.TestCase):
    def test_project_id_is_cached_while_policy_and_evaluations_are_refetched(self) -> None:
        policy = {
            "id": 7,
            "isEnabled": True,
            "isBlocking": True,
            "type": {"displayName": "Build"},
            "settings": {
                "scope": [
                    {
                        "refName": "refs/heads/main",
                        "repositoryId": "repo-id",
                    }
                ]
            },
        }
        pending = {"configuration": {"id": 7}, "status": "running"}
        approved = {"configuration": {"id": 7}, "status": "approved"}
        client = AdoClient.__new__(AdoClient)
        client._project_id = None
        client.request = Mock(
            side_effect=[
                {"value": [policy]},
                {"value": [{"name": "deepwiki-open", "id": "project-id"}]},
                {"value": [pending]},
                {"value": [policy]},
                {"value": [approved]},
            ]
        )

        first_policies, first_evaluations = client.policy_state("repo-id", 6)
        second_policies, second_evaluations = client.policy_state("repo-id", 6)

        self.assertEqual(first_policies, [policy])
        self.assertEqual(first_evaluations, [pending])
        self.assertEqual(second_policies, [policy])
        self.assertEqual(second_evaluations, [approved])
        self.assertEqual(client.request.call_count, 5)
        project_lookups = [
            call for call in client.request.call_args_list
            if call.args[1] == "_apis/projects"
        ]
        self.assertEqual(len(project_lookups), 1)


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

    def test_approved_build_without_hash_metadata_still_blocks_completion(self) -> None:
        evaluation = {**self.evaluation, "context": {"buildId": 22}}
        failures = blocking_policy_failures([self.policy], [evaluation], self.pr)
        self.assertTrue(any("current source SHA" in failure for failure in failures))
        self.assertTrue(any("current target SHA" in failure for failure in failures))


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

    def test_pending_reviewer_policy_blocks_completion(self) -> None:
        policy = {
            "id": 8,
            "type": {"displayName": "Minimum number of reviewers"},
        }
        evaluation = {
            "configuration": {"id": 8},
            "status": "running",
            "context": {},
        }

        failures = blocking_policy_failures([policy], [evaluation], self.pr)

        self.assertEqual(
            failures,
            ["Minimum number of reviewers policy 8 is running."],
        )

    def test_complete_does_not_merge_while_reviewer_policy_is_pending(self) -> None:
        args = build_parser().parse_args(["complete", "6", "--timeout", "1"])
        client = Mock()
        client.repository_id.return_value = "repo-id"
        client.pull_request.return_value = {
            "pullRequestId": 6,
            "status": "active",
            "targetRefName": "refs/heads/main",
            "isDraft": False,
            "mergeStatus": "succeeded",
            "lastMergeSourceCommit": {"commitId": "source-sha"},
            "lastMergeTargetCommit": {"commitId": "target-sha"},
        }
        reviewer_policy = {
            "id": 8,
            "type": {"displayName": "Minimum number of reviewers"},
        }
        reviewer_evaluation = {
            "configuration": {"id": 8},
            "status": "running",
            "context": {},
        }
        client.policy_state.return_value = ([reviewer_policy], [reviewer_evaluation])

        with (
            patch("ado_pr.time.monotonic", side_effect=[0.0, 0.0, 2.0]),
            patch("ado_pr.time.sleep"),
            self.assertRaisesRegex(
                AdoError, "Timed out waiting for current blocking policies"
            ),
        ):
            complete_pr(args, client)

        client.request.assert_not_called()



class PrResolutionTests(unittest.TestCase):
    @patch("ado_pr._current_branch", return_value="feature/workflow")
    def test_resolves_unique_pr_from_current_topic_branch(self, current_branch) -> None:
        client = Mock()
        client.active_pr_for_branch.return_value = {"pullRequestId": 6}

        self.assertEqual(resolve_pr_id(client, "repo-id", None), 6)
        client.active_pr_for_branch.assert_called_once_with("repo-id", "feature/workflow")

    def test_explicit_pr_id_does_not_require_a_topic_branch(self) -> None:
        with patch("ado_pr._current_branch", side_effect=AssertionError):
            self.assertEqual(resolve_pr_id(Mock(), "repo-id", 6), 6)

    @patch("ado_pr._current_branch", return_value="feature/no-pr")
    def test_missing_active_pr_fails_closed(self, _) -> None:
        client = Mock()
        client.active_pr_for_branch.return_value = None
        with self.assertRaisesRegex(AdoError, "No active PR"):
            resolve_pr_id(client, "repo-id", None)

    @patch("ado_pr._current_branch", return_value="feature/multiple-prs")
    def test_ambiguous_active_prs_fail_closed(self, _) -> None:
        client = Mock()
        client.active_pr_for_branch.side_effect = AdoError("Found 2 active PRs; refusing to choose.")
        with self.assertRaisesRegex(AdoError, "Found 2 active PRs"):
            resolve_pr_id(client, "repo-id", None)


    @patch("ado_pr._current_branch", side_effect=AdoError("Run this operation from a topic branch"))
    def test_omitted_pr_id_on_main_fails_closed(self, _) -> None:
        with self.assertRaisesRegex(AdoError, "topic branch"):
            resolve_pr_id(Mock(), "repo-id", None)

    def test_optional_pr_id_and_sync_flag_parse(self) -> None:
        parser = build_parser()
        self.assertIsNone(parser.parse_args(["status"]).pr_id)
        complete = parser.parse_args(["complete", "--sync-main"])
        self.assertIsNone(complete.pr_id)
        self.assertTrue(complete.sync_main)
        self.assertEqual(parser.parse_args(["sync-main"]).command, "sync-main")

    def test_sync_preflight_runs_before_api_access(self) -> None:
        args = build_parser().parse_args(["complete", "6", "--sync-main"])
        client = Mock()
        with (
            patch("ado_pr.preflight_main_sync", side_effect=AdoError("dirty or diverged main")),
            self.assertRaisesRegex(AdoError, "dirty or diverged"),
        ):
            complete_pr(args, client)
        client.repository_id.assert_not_called()

    def test_preflight_rejects_non_fast_forward_before_remote_write(self) -> None:
        with (
            patch("ado_pr._require_clean_worktree"),
            patch("ado_pr._git", side_effect=["", AdoError("not an ancestor")]) as git,
            self.assertRaisesRegex(AdoError, "cannot fast-forward"),
        ):
            preflight_main_sync()
        git.assert_any_call("fetch", "origin", "main")
        git.assert_any_call("merge-base", "--is-ancestor", "main", "FETCH_HEAD")


    def test_sync_occurs_only_after_verified_completion(self) -> None:
        args = build_parser().parse_args(["complete", "6", "--sync-main"])
        client = Mock()
        client.repository_id.return_value = "repo-id"
        client.pull_request.return_value = {
            "pullRequestId": 6,
            "status": "completed",
            "targetRefName": "refs/heads/main",
            "lastMergeCommit": {"commitId": "merge-sha"},
        }
        client.request.return_value = {
            "value": [{"name": "refs/heads/main", "objectId": "merge-sha"}]
        }
        with (
            patch("ado_pr.preflight_main_sync"),
            patch("ado_pr.sync_main") as sync_main,
        ):
            complete_pr(args, client)
        sync_main.assert_called_once_with(args, None)

    def test_sync_reports_verified_clean_head(self) -> None:
        args = build_parser().parse_args(["sync-main"])
        output = StringIO()
        with (
            patch("ado_pr.preflight_main_sync"),
            patch(
                "ado_pr._git",
                side_effect=["feature/workflow", "", "", "abcdef0123456789", "abcdef0123456789"],
            ),
            patch("ado_pr._require_clean_worktree") as require_clean,
            redirect_stdout(output),
        ):
            sync_main(args, None)
        self.assertIn("abcdef012345", output.getvalue())
        self.assertIn("worktree clean", output.getvalue())
        require_clean.assert_called_once_with()

    def test_sync_refuses_to_report_if_local_head_differs_from_fetched_main(self) -> None:
        args = build_parser().parse_args(["sync-main"])
        with (
            patch("ado_pr.preflight_main_sync"),
            patch("ado_pr._git", side_effect=["main", "", "fetched-sha", "local-sha"]),
            patch("ado_pr._require_clean_worktree"),
            self.assertRaisesRegex(AdoError, "does not match fetched origin/main"),
        ):
            sync_main(args, None)


    def test_sync_does_not_run_if_main_verification_fails(self) -> None:
        args = build_parser().parse_args(["complete", "6", "--sync-main"])
        client = Mock()
        client.repository_id.return_value = "repo-id"
        client.pull_request.return_value = {
            "pullRequestId": 6,
            "status": "completed",
            "targetRefName": "refs/heads/main",
            "lastMergeCommit": {"commitId": "merge-sha"},
        }
        client.request.return_value = {"value": []}
        with (
            patch("ado_pr.preflight_main_sync"),
            patch("ado_pr.sync_main") as sync_main,
            self.assertRaisesRegex(AdoError, "main does not point"),
        ):
            complete_pr(args, client)
        sync_main.assert_not_called()





class ShipWorkflowTests(unittest.TestCase):
    def test_ship_creates_pr_then_completes_and_syncs_main(self) -> None:
        args = build_parser().parse_args(
            ["ship", "--title", "Title", "--description", "Description", "--timeout", "45"]
        )
        client = Mock()
        with (
            patch("ado_pr.create_pr") as create,
            patch("ado_pr.complete_pr") as complete,
        ):
            ship_pr(args, client)

        create.assert_called_once_with(args, client)
        complete_args, complete_client = complete.call_args.args
        self.assertIsNone(complete_args.pr_id)
        self.assertTrue(complete_args.sync_main)
        self.assertEqual(complete_args.timeout, 45)
        self.assertIs(complete_client, client)

    def test_create_failure_prevents_ship_completion(self) -> None:
        args = build_parser().parse_args(["ship"])
        client = Mock()
        with (
            patch("ado_pr.create_pr", side_effect=AdoError("push failed")),
            patch("ado_pr.complete_pr") as complete,
            self.assertRaisesRegex(AdoError, "push failed"),
        ):
            ship_pr(args, client)
        complete.assert_not_called()


class PolicyProgressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pr = {
            "lastMergeSourceCommit": {"commitId": "source-sha"},
            "lastMergeTargetCommit": {"commitId": "target-sha"},
            "mergeStatus": "queued",
        }
        self.policy = {"id": 7, "type": {"displayName": "Build"}}

    def test_running_build_progress_names_policy_and_build(self) -> None:
        evaluation = {
            "configuration": {"id": 7},
            "status": "running",
            "context": {
                "buildId": 22,
                "lastMergeSourceCommitId": "source-sha",
                "lastMergeTargetCommitId": "target-sha",
            },
        }
        summary = policy_wait_summary([self.policy], [evaluation], self.pr)
        self.assertIn("Build policy 7: running, build 22", summary)
        self.assertIn("mergeability: queued", summary)

    def test_missing_evaluation_is_named(self) -> None:
        summary = policy_wait_summary([self.policy], [], self.pr)
        self.assertIn("Build policy 7: awaiting evaluation", summary)

    def test_queued_build_without_hashes_reports_pending_metadata(self) -> None:
        evaluation = {
            "configuration": {"id": 7},
            "status": "queued",
            "context": {"buildId": 37},
        }
        summary = policy_wait_summary([self.policy], [evaluation], self.pr)
        self.assertIn("validation metadata pending (source SHA, target SHA)", summary)
        self.assertNotIn("SHA mismatch", summary)


    def test_stale_source_validation_is_named(self) -> None:
        evaluation = {
            "configuration": {"id": 7},
            "status": "approved",
            "context": {
                "lastMergeSourceCommitId": "old-source-sha",
                "lastMergeTargetCommitId": "target-sha",
            },
        }
        summary = policy_wait_summary([self.policy], [evaluation], self.pr)
        self.assertIn("source SHA mismatch", summary)

    def test_current_approved_policy_has_no_pending_summary(self) -> None:
        evaluation = {
            "configuration": {"id": 7},
            "status": "approved",
            "context": {
                "lastMergeSourceCommitId": "source-sha",
                "lastMergeTargetCommitId": "target-sha",
            },
        }
        pr = {**self.pr, "mergeStatus": "succeeded"}
        self.assertIsNone(policy_wait_summary([self.policy], [evaluation], pr))

    def test_progress_changes_immediately_and_heartbeats_are_throttled(self) -> None:
        progress = "Build policy 7: queued"
        output = StringIO()
        with redirect_stdout(output):
            previous, reported_at = _report_policy_progress(progress, None, 100, 100)
            previous, reported_at = _report_policy_progress(
                progress, previous, reported_at, 129
            )
            previous, reported_at = _report_policy_progress(
                "Build policy 7: running", previous, reported_at, 129
            )
            previous, reported_at = _report_policy_progress(
                previous, previous, reported_at, 158
            )
            _report_policy_progress(previous, previous, reported_at, 159)
        self.assertEqual(output.getvalue().count("Waiting for ADO:"), 2)
        self.assertIn("Still waiting for ADO: Build policy 7: running (30s", output.getvalue())


class PrCreationProgressTests(unittest.TestCase):
    def test_push_and_lookup_stages_are_reported(self) -> None:
        args = build_parser().parse_args(["create", "--title", "Test PR"])
        client = Mock()
        client.repository_id.return_value = "repo-id"
        client.active_pr_for_branch.return_value = {
            "pullRequestId": 7,
            "title": "Test PR",
            "status": "active",
            "mergeStatus": "queued",
            "sourceRefName": "refs/heads/feature/progress",
            "targetRefName": "refs/heads/main",
        }
        output = StringIO()
        with (
            patch("ado_pr._require_clean_worktree"),
            patch("ado_pr._current_branch", return_value="feature/progress"),
            patch("ado_pr._git", return_value="source-sha") as git,
            redirect_stdout(output),
        ):
            create_pr(args, client)
        self.assertIn("Pushing topic branch 'feature/progress' to origin...", output.getvalue())
        self.assertIn("Branch pushed; looking for an active PR...", output.getvalue())
        git.assert_any_call(
            "push",
            "--progress",
            "--set-upstream",
            "origin",
            "feature/progress",
            stream_stderr=True,
        )

class GitProgressTests(unittest.TestCase):
    @patch("ado_pr.subprocess.run")
    def test_git_streams_stderr_and_captures_stdout(self, run: Mock) -> None:
        run.return_value = Mock(returncode=0, stdout=" push output\n", stderr=None)
        self.assertEqual(_git("push", "--progress", stream_stderr=True), "push output")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertNotIn("capture_output", kwargs)
        self.assertIs(kwargs["stderr"], sys.stdout)

    @patch("ado_pr.subprocess.run")
    def test_streamed_git_failure_still_raises(self, run: Mock) -> None:
        run.return_value = Mock(returncode=1, stdout="", stderr=None)
        with self.assertRaisesRegex(AdoError, "see streamed Git output"):
            _git("push", "--progress", stream_stderr=True)


if __name__ == "__main__":
    unittest.main()
