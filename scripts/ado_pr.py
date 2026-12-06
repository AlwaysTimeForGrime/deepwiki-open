"""Small, local-only Azure DevOps PR workflow for this repository.

Credentials are read from .env and passed to curl through stdin, never argv or
output. All requests use the pinned local TLS certificate and NTLM.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
COLLECTION_URL = "https://192.168.1.5:8445/DefaultCollection"
PROJECT = "deepwiki-open"
REPOSITORY = "deepwiki-open"
TARGET_BRANCH = "main"
API_VERSION = "7.1"
CERT_RELATIVE_PATH = Path("DeepwikiOpen") / "ado-server-192.168.1.5.pem"


class AdoError(RuntimeError):
    """An expected local workflow or Azure DevOps API failure."""


def _curl_quote(value: str) -> str:
    if "\r" in value or "\n" in value:
        raise AdoError("Credentials or request values cannot contain newlines.")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def blocking_policy_failures(
    policies: list[dict[str, Any]],
    evaluations: list[dict[str, Any]],
    pr: dict[str, Any],
) -> list[str]:
    """Return reasons why required target-branch policies are not current/pass."""
    if not policies:
        return ["No enabled blocking policy is configured for main."]

    evaluations_by_id = {
        str((item.get("configuration") or {}).get("id")): item
        for item in evaluations
    }
    source_sha = (pr.get("lastMergeSourceCommit") or {}).get("commitId")
    target_sha = (pr.get("lastMergeTargetCommit") or {}).get("commitId")
    failures: list[str] = []

    for policy in policies:
        policy_id = str(policy.get("id"))
        name = (policy.get("type") or {}).get("displayName") or "Required policy"
        evaluation = evaluations_by_id.get(policy_id)
        if evaluation is None:
            failures.append(f"{name} policy {policy_id} has no evaluation yet.")
            continue
        status = evaluation.get("status")
        if status != "approved":
            failures.append(f"{name} policy {policy_id} is {status or 'unknown'}.")
            continue

        context = evaluation.get("context") or {}
        if context.get("buildIsNotCurrent") is True:
            failures.append(f"{name} policy {policy_id} evaluated a stale build.")
        if name.lower() == "build":
            if context.get("lastMergeSourceCommitId") != source_sha:
                failures.append(f"Build policy {policy_id} did not validate the current source SHA.")
            if context.get("lastMergeTargetCommitId") != target_sha:
                failures.append(f"Build policy {policy_id} did not validate the current target SHA.")

    return failures


def policy_wait_summary(
    policies: list[dict[str, Any]],
    evaluations: list[dict[str, Any]],
    pr: dict[str, Any],
) -> str | None:
    """Describe blocking policy work that still prevents PR completion."""
    if not policies:
        pending = ["no enabled blocking policy is configured for main"]
    else:
        evaluations_by_id = {
            str((item.get("configuration") or {}).get("id")): item
            for item in evaluations
        }
        source_sha = (pr.get("lastMergeSourceCommit") or {}).get("commitId")
        target_sha = (pr.get("lastMergeTargetCommit") or {}).get("commitId")
        pending = []

        for policy in policies:
            policy_id = str(policy.get("id"))
            name = (policy.get("type") or {}).get("displayName") or "Required policy"
            evaluation = evaluations_by_id.get(policy_id)
            if evaluation is None:
                pending.append(f"{name} policy {policy_id}: awaiting evaluation")
                continue

            context = evaluation.get("context") or {}
            issues = []
            status = evaluation.get("status") or "unknown"
            if status != "approved":
                issues.append(status)
            if context.get("buildIsNotCurrent") is True:
                issues.append("stale validation")
            if name.lower() == "build":
                evaluated_source = context.get("lastMergeSourceCommitId")
                evaluated_target = context.get("lastMergeTargetCommitId")
                missing_sha = []
                if not source_sha or not evaluated_source:
                    missing_sha.append("source SHA")
                elif evaluated_source != source_sha:
                    issues.append("source SHA mismatch")
                if not target_sha or not evaluated_target:
                    missing_sha.append("target SHA")
                elif evaluated_target != target_sha:
                    issues.append("target SHA mismatch")
                if missing_sha:
                    issues.append(
                        f"validation metadata pending ({', '.join(missing_sha)})"
                    )
            if issues:
                build_id = context.get("buildId")
                build = f", build {build_id}" if build_id is not None else ""
                pending.append(
                    f"{name} policy {policy_id}: {', '.join(issues)}{build}"
                )

    merge_status = pr.get("mergeStatus")
    if merge_status != "succeeded":
        pending.append(f"mergeability: {merge_status or 'awaiting evaluation'}")
    return "; ".join(pending) or None


def _report_policy_progress(
    current: str | None,
    previous: str | None,
    last_reported_at: float,
    now: float,
) -> tuple[str | None, float]:
    if current is None:
        return previous, last_reported_at
    if current != previous:
        print(f"Waiting for ADO: {current}", flush=True)
        return current, now

    elapsed = now - last_reported_at
    if elapsed >= 30:
        print(
            f"Still waiting for ADO: {current} ({int(elapsed)}s since last update)",
            flush=True,
        )
        return current, now
    return previous, last_reported_at


class AdoClient:
    def __init__(self) -> None:
        values = dotenv_values(ROOT / ".env")
        username = os.environ.get("AZURE_USERNAME") or values.get("AZURE_USERNAME")
        password = os.environ.get("AZURE_PASSWORD") or values.get("AZURE_PASSWORD")
        if not username or not password:
            raise AdoError(
                "AZURE_USERNAME and AZURE_PASSWORD must be set in the process "
                "environment or .env."
            )
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            raise AdoError("LOCALAPPDATA is not set; this helper requires Windows.")
        self.certificate = Path(local_app_data) / CERT_RELATIVE_PATH
        if not self.certificate.is_file():
            raise AdoError(f"ADO TLS certificate not found: {self.certificate}")
        self._auth = _curl_quote(f"{username}:{password}")
        self._certificate = _curl_quote(str(self.certificate))
        self._project_id: str | None = None

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{COLLECTION_URL}/{path.lstrip('/')}"
        query = dict(params or {})
        query.setdefault("api-version", API_VERSION)
        url = f"{url}?{urlencode(query)}"
        config = [
            f"url = {_curl_quote(url)}",
            "ntlm",
            f"user = {self._auth}",
            f"cacert = {self._certificate}",
            f"request = {_curl_quote(method)}",
            'header = "Accept: application/json"',
        ]
        if body is not None:
            config.extend(
                [
                    'header = "Content-Type: application/json"',
                    f"data = {_curl_quote(json.dumps(body, separators=(',', ':')))}",
                ]
            )
        process = subprocess.run(
            [
                "curl.exe",
                "--config",
                "-",
                "--noproxy",
                "*",
                "--silent",
                "--show-error",
                "--max-time",
                "30",
                "--write-out",
                "__ADO_HTTP_STATUS__:%{http_code}",
            ],
            input="\n".join(config) + "\n",
            capture_output=True,
            text=True,
            check=False,
        )
        if process.returncode:
            raise AdoError(f"ADO HTTPS request failed (curl exit {process.returncode}).")
        try:
            response_text, status_text = process.stdout.rsplit("__ADO_HTTP_STATUS__:", 1)
            status_code = int(status_text.strip())
        except (ValueError, IndexError) as exc:
            raise AdoError("ADO returned an unreadable HTTP response.") from exc
        try:
            response = json.loads(response_text.lstrip("\r\n\ufeff")) if response_text.strip() else {}
        except json.JSONDecodeError as exc:
            raise AdoError(f"ADO returned non-JSON content (HTTP {status_code}).") from exc
        if status_code < 200 or status_code >= 300:
            message = response.get("message") if isinstance(response, dict) else None
            raise AdoError(f"ADO returned HTTP {status_code}: {message or 'request rejected'}")
        return response

    def repository_id(self) -> str:
        result = self.request(
            "GET",
            f"{quote(PROJECT, safe='')}/_apis/git/repositories",
        )
        for repository in result.get("value", []):
            if repository.get("name") == REPOSITORY:
                return repository["id"]
        raise AdoError(f"Repository {REPOSITORY!r} was not found in project {PROJECT!r}.")

    def pull_request(self, repo_id: str, pr_id: int) -> dict[str, Any]:
        return self.request(
            "GET",
            f"{quote(PROJECT, safe='')}/_apis/git/repositories/{repo_id}/pullrequests/{pr_id}",
        )

    def policy_state(
        self, repo_id: str, pr_id: int
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        project_path = quote(PROJECT, safe="")
        configs = self.request("GET", f"{project_path}/_apis/policy/configurations")
        target_ref = f"refs/heads/{TARGET_BRANCH}"
        policies = []
        for config in configs.get("value", []):
            if not config.get("isEnabled") or not config.get("isBlocking"):
                continue
            scopes = (config.get("settings") or {}).get("scope", [])
            for scope in scopes:
                ref_name = scope.get("refName", "")
                repo_scope = scope.get("repositoryId")
                ref_matches = ref_name == target_ref or (
                    scope.get("matchKind") == "Prefix" and target_ref.startswith(ref_name)
                )
                if ref_matches and repo_scope in (None, repo_id):
                    policies.append(config)
                    break

        artifact_id = f"vstfs:///CodeReview/CodeReviewId/{self.project_id}/{pr_id}"
        evaluations = self.request(
            "GET",
            f"{project_path}/_apis/policy/evaluations",
            params={"artifactId": artifact_id, "api-version": "7.1-preview.1"},
        )
        return policies, evaluations.get("value", [])

    @property
    def project_id(self) -> str:
        if self._project_id is None:
            result = self.request("GET", "_apis/projects", params={"projectNameFilter": PROJECT})
            for project in result.get("value", []):
                if project.get("name") == PROJECT:
                    self._project_id = project["id"]
                    break
            else:
                raise AdoError(f"Project {PROJECT!r} was not found.")
        return self._project_id

    def active_pr_for_branch(self, repo_id: str, branch: str) -> dict[str, Any] | None:
        result = self.request(
            "GET",
            f"{quote(PROJECT, safe='')}/_apis/git/repositories/{repo_id}/pullrequests",
            params={
                "searchCriteria.sourceRefName": f"refs/heads/{branch}",
                "searchCriteria.targetRefName": f"refs/heads/{TARGET_BRANCH}",
                "searchCriteria.status": "active",
            },
        )
        matches = result.get("value", [])
        if len(matches) > 1:
            raise AdoError(f"Found {len(matches)} active PRs for branch {branch!r}; refusing to choose.")
        return matches[0] if matches else None


def _git(*args: str, stream_stderr: bool = False) -> str:
    if stream_stderr:
        result = subprocess.run(
            ["git", *args],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=sys.stdout,
            text=True,
            check=False,
        )
    else:
        result = subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    if result.returncode:
        detail = (result.stderr or "").strip() or (result.stdout or "").strip()
        if not detail and stream_stderr:
            detail = "see streamed Git output"
        raise AdoError(f"git {' '.join(args)} failed: {detail}")
    return (result.stdout or "").strip()


def _require_clean_worktree() -> None:
    if _git("status", "--porcelain"):
        raise AdoError("Worktree is not clean; commit or preserve local changes before this operation.")


def _current_branch() -> str:
    branch = _git("branch", "--show-current")
    if not branch or branch == TARGET_BRANCH:
        raise AdoError("Run this operation from a topic branch, not main or detached HEAD.")
    return branch


def _print_pr(pr: dict[str, Any]) -> None:
    print(
        json.dumps(
            {
                "id": pr.get("pullRequestId"),
                "title": pr.get("title"),
                "status": pr.get("status"),
                "mergeStatus": pr.get("mergeStatus"),
                "source": pr.get("sourceRefName"),
                "target": pr.get("targetRefName"),
                "url": pr.get("url"),
            },
            indent=2,
        )
    )


def create_pr(args: argparse.Namespace, client: AdoClient) -> None:
    _require_clean_worktree()
    branch = _current_branch()
    commit = _git("rev-parse", "HEAD")
    title = args.title or _git("log", "-1", "--format=%s")
    if not title:
        raise AdoError("The latest commit has no subject; pass --title explicitly.")
    print(f"Pushing topic branch {branch!r} to origin...", flush=True)
    _git(
        "push",
        "--progress",
        "--set-upstream",
        "origin",
        branch,
        stream_stderr=True,
    )

    print("Branch pushed; looking for an active PR...", flush=True)
    repo_id = client.repository_id()
    existing = client.active_pr_for_branch(repo_id, branch)
    if existing:
        print("An active PR already exists; leaving it unchanged.")
        _print_pr(existing)
        return

    print(f"No active PR found; creating one targeting {TARGET_BRANCH}...", flush=True)
    pr = client.request(
        "POST",
        f"{quote(PROJECT, safe='')}/_apis/git/repositories/{repo_id}/pullrequests",
        body={
            "sourceRefName": f"refs/heads/{branch}",
            "targetRefName": f"refs/heads/{TARGET_BRANCH}",
            "title": title,
            "description": args.description
            or f"Source commit: {commit}\n\nCreated by the repository ADO PR helper.",
            "isDraft": False,
        },
    )
    _print_pr(pr)


def ship_pr(args: argparse.Namespace, client: AdoClient) -> None:
    """Push/create the current branch PR, then explicitly complete and sync it."""
    create_pr(args, client)
    complete_pr(
        argparse.Namespace(pr_id=None, sync_main=True, timeout=args.timeout),
        client,
    )


def resolve_pr_id(client: AdoClient, repo_id: str, pr_id: int | None) -> int:
    if pr_id is not None:
        return pr_id
    branch = _current_branch()
    pr = client.active_pr_for_branch(repo_id, branch)
    if pr is None:
        raise AdoError(f"No active PR from topic branch {branch!r} targets main.")
    return int(pr["pullRequestId"])


def show_status(args: argparse.Namespace, client: AdoClient) -> None:
    repo_id = client.repository_id()
    pr_id = resolve_pr_id(client, repo_id, args.pr_id)
    pr = client.pull_request(repo_id, pr_id)
    policies, evaluations = client.policy_state(repo_id, pr_id)
    _print_pr(pr)
    print(
        json.dumps(
            {
                "requiredPolicies": [
                    {
                        "id": policy.get("id"),
                        "name": (policy.get("settings") or {}).get("displayName")
                        or (policy.get("type") or {}).get("displayName"),
                    }
                    for policy in policies
                ],
                "evaluations": [
                    {
                        "policyId": (item.get("configuration") or {}).get("id"),
                        "status": item.get("status"),
                        "buildId": (item.get("context") or {}).get("buildId"),
                    }
                    for item in evaluations
                ],
            },
            indent=2,
        )
    )


def require_main_target(pr: dict[str, Any]) -> None:
    if pr.get("targetRefName") != f"refs/heads/{TARGET_BRANCH}":
        raise AdoError("This helper only completes PRs targeting main.")


def complete_pr(args: argparse.Namespace, client: AdoClient) -> None:
    if args.sync_main:
        preflight_main_sync()
    repo_id = client.repository_id()
    pr_id = resolve_pr_id(client, repo_id, args.pr_id)
    deadline = time.monotonic() + args.timeout
    pr: dict[str, Any]
    last_progress: str | None = None
    last_progress_at = time.monotonic()
    policy_check_started = False
    while True:
        pr = client.pull_request(repo_id, pr_id)
        require_main_target(pr)
        if pr.get("status") == "completed":
            verify_main(client, repo_id, pr)
            _print_pr(pr)
            if args.sync_main:
                sync_main(args, None)
            return
        if pr.get("status") != "active":
            raise AdoError(f"PR {pr_id} is {pr.get('status')!r}, not active.")
        if pr.get("isDraft"):
            raise AdoError("Draft PRs cannot be completed by this helper.")
        if pr.get("mergeStatus") == "conflicts":
            raise AdoError("ADO reports merge conflicts; refusing completion.")

        if not policy_check_started:
            print(f"Checking required policies for PR {pr_id}...", flush=True)
            policy_check_started = True
        policies, evaluations = client.policy_state(repo_id, pr_id)
        failures = blocking_policy_failures(policies, evaluations, pr)
        if not failures and pr.get("mergeStatus") == "succeeded":
            source_commit = (pr.get("lastMergeSourceCommit") or {}).get("commitId")
            if not source_commit:
                raise AdoError("ADO did not report the current source commit SHA.")
            client.request(
                "PATCH",
                f"{quote(PROJECT, safe='')}/_apis/git/repositories/{repo_id}/pullrequests/{pr_id}",
                body={
                    "status": "completed",
                    "lastMergeSourceCommit": {"commitId": source_commit},
                    "completionOptions": {
                        "mergeStrategy": "noFastForward",
                        "deleteSourceBranch": False,
                        "transitionWorkItems": False,
                    },
                },
            )
            break

        terminal_failure = any(
            any(
                marker in failure
                for marker in (" is rejected.", " is broken.", " is failed.", " is error.")
            )
            for failure in failures
        )
        if terminal_failure:
            raise AdoError("Required policy failed: " + "; ".join(failures))
        progress = policy_wait_summary(policies, evaluations, pr)
        if time.monotonic() >= deadline:
            raise AdoError(
                "Timed out waiting for current blocking policies: "
                + ("; ".join(failures) or progress or "mergeability is still pending.")
            )
        last_progress, last_progress_at = _report_policy_progress(
            progress, last_progress, last_progress_at, time.monotonic()
        )
        time.sleep(min(15, max(1, deadline - time.monotonic())))

    while time.monotonic() < deadline:
        pr = client.pull_request(repo_id, pr_id)
        if pr.get("status") == "completed":
            verify_main(client, repo_id, pr)
            _print_pr(pr)
            if args.sync_main:
                sync_main(args, None)
            return
        if pr.get("mergeStatus") in {"conflicts", "failure", "rejectedByPolicy"}:
            raise AdoError(f"ADO did not complete the merge: {pr.get('mergeStatus')}.")
        time.sleep(5)
    raise AdoError("ADO accepted completion but the PR did not finish before the timeout.")




def verify_main(client: AdoClient, repo_id: str, pr: dict[str, Any]) -> None:
    merge_commit = (pr.get("lastMergeCommit") or {}).get("commitId")
    if not merge_commit:
        raise AdoError("Completed PR has no merge commit SHA.")
    refs = client.request(
        "GET",
        f"{quote(PROJECT, safe='')}/_apis/git/repositories/{repo_id}/refs",
        params={"filter": f"heads/{TARGET_BRANCH}"},
    )
    main = next(
        (ref for ref in refs.get("value", []) if ref.get("name") == f"refs/heads/{TARGET_BRANCH}"),
        None,
    )
    if not main or main.get("objectId") != merge_commit:
        raise AdoError("PR reports completed, but main does not point to its merge commit.")


def preflight_main_sync() -> None:
    """Fail before remote merge if local main cannot fast-forward to origin/main."""
    _require_clean_worktree()
    _git("fetch", "origin", TARGET_BRANCH)
    try:
        _git("merge-base", "--is-ancestor", TARGET_BRANCH, "FETCH_HEAD")
    except AdoError as exc:
        raise AdoError(
            f"Local {TARGET_BRANCH} cannot fast-forward to fetched "
            f"origin/{TARGET_BRANCH}; synchronize it before merging."
        ) from exc


def sync_main(_: argparse.Namespace, __: AdoClient | None) -> None:
    preflight_main_sync()
    if _git("branch", "--show-current") != TARGET_BRANCH:
        _git("switch", TARGET_BRANCH)
    _git("pull", "--ff-only", "origin", TARGET_BRANCH)
    fetched_head = _git("rev-parse", "FETCH_HEAD")
    head = _git("rev-parse", "HEAD")
    if head != fetched_head:
        raise AdoError("Local main does not match fetched origin/main after pull.")
    _require_clean_worktree()
    print(f"Local main synchronized with origin/main at {head[:12]}; worktree clean.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local, policy-gated ADO PR workflow.")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="Push the current topic branch and create/reuse its PR.")
    create.add_argument("--title")
    create.add_argument("--description")
    ship = commands.add_parser(
        "ship",
        help="Push/create or reuse a PR, pass policies, merge, and sync main.",
    )
    ship.add_argument("--title")
    ship.add_argument("--description")
    ship.add_argument("--timeout", type=int, default=1800, help="Maximum policy/merge wait in seconds.")

    status = commands.add_parser("status", help="Show PR and required-policy state.")
    status.add_argument("pr_id", type=int, nargs="?")
    complete = commands.add_parser(
        "complete",
        help="Wait for policies, complete the PR, and verify main.",
    )
    complete.add_argument("pr_id", type=int, nargs="?")
    complete.add_argument(
        "--sync-main",
        action="store_true",
        help="After verified merge, switch to main and fast-forward pull.",
    )
    complete.add_argument("--timeout", type=int, default=1800, help="Maximum policy/merge wait in seconds.")
    commands.add_parser(
        "sync-main",
        help="Switch to main and fast-forward pull; requires a clean worktree.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "sync-main":
            sync_main(args, None)
        else:
            client = AdoClient()
            {
                "create": create_pr,
                "ship": ship_pr,
                "status": show_status,
                "complete": complete_pr,
            }[args.command](args, client)
    except AdoError as exc:
        print(f"ADO PR workflow: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
