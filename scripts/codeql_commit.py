"""Run CodeQL for a commit that exists in the public GitHub mirror."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_REPO = "AlwaysTimeForGrime/deepwiki-open"
DEFAULT_REF = "main"
DEFAULT_WORKFLOW = "codeql-commit.yml"
DEFAULT_CACHE_DIR = Path(".security/codeql")
DEFAULT_TIMEOUT = 30 * 60
POLL_INTERVAL = 5
RUN_LOOKUP_TIMEOUT = 90
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


class CodeQLCommitError(RuntimeError):
    """Raised when the mirror, workflow, or CodeQL run cannot be used."""


def _gh_executable() -> str:
    executable = shutil.which("gh")
    if not executable:
        raise CodeQLCommitError("The GitHub CLI ('gh') was not found on PATH.")
    return executable


def run_gh(
    args: Iterable[str], *, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run a gh command and return its completed process."""
    command = [_gh_executable(), *args]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise CodeQLCommitError(detail or f"gh exited with code {result.returncode}")
    return result


def gh_json(args: Iterable[str]) -> Any:
    result = run_gh(args)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise CodeQLCommitError(f"gh returned invalid JSON: {exc}") from exc


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def git_head() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise CodeQLCommitError("Could not resolve HEAD; pass --sha explicitly.")
    return result.stdout.strip()


def resolve_mirror_commit(repo: str, sha: str) -> str:
    """Return the full commit SHA if it exists in the mirror."""
    result = run_gh(["api", f"repos/{repo}/commits/{sha}"], check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise CodeQLCommitError(
            f"Commit {sha!r} is not available in {repo}. Sync the mirror or choose a mirrored commit. {detail}"
        )
    data = json.loads(result.stdout)
    resolved = data.get("sha")
    if not isinstance(resolved, str) or not FULL_SHA.match(resolved):
        raise CodeQLCommitError(f"GitHub did not return a full commit SHA for {sha!r}.")
    return resolved


def require_workflow(repo: str, workflow: str) -> None:
    result = run_gh(["api", f"repos/{repo}/actions/workflows/{workflow}"], check=False)
    if result.returncode != 0:
        raise CodeQLCommitError(
            f"Workflow {workflow!r} is not on the mirror's default branch. "
            "Add .github/workflows/codeql-commit.yml to main (or sync it from the ADO source)."
        )


def cache_dir(cache_root: Path, sha: str) -> Path:
    return cache_root / sha


def load_cached_summary(cache_root: Path, sha: str) -> dict[str, Any] | None:
    path = cache_dir(cache_root, sha) / "summary.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def dispatch_workflow(repo: str, workflow: str, ref: str, sha: str) -> float:
    dispatched_at = time.time()
    run_gh(["workflow", "run", workflow, "--ref", ref, "-f", f"sha={sha}", "-R", repo])
    return dispatched_at


def list_runs(repo: str, workflow: str) -> list[dict[str, Any]]:
    data = gh_json(
        [
            "run",
            "list",
            "-R",
            repo,
            "--workflow",
            workflow,
            "--limit",
            "50",
            "--json",
            "databaseId,displayTitle,status,conclusion,createdAt,url,event",
        ]
    )
    if not isinstance(data, list):
        raise CodeQLCommitError("gh run list returned an unexpected payload.")
    return data


def _parse_iso(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def find_run_for_sha(
    runs: list[dict[str, Any]],
    sha: str,
    *,
    dispatched_at: float | None = None,
) -> dict[str, Any] | None:
    """Find the run for a commit, preferring an exact run-name match."""
    exact = [run for run in runs if run.get("displayTitle") == f"CodeQL commit {sha}"]
    if exact:
        return max(exact, key=lambda run: run.get("createdAt", ""))

    contains = [run for run in runs if sha in str(run.get("displayTitle", ""))]
    if contains:
        return max(contains, key=lambda run: run.get("createdAt", ""))

    if dispatched_at is None:
        return None

    cutoff = dispatched_at - 60
    candidates = []
    for run in runs:
        if run.get("event") != "workflow_dispatch":
            continue
        created = _parse_iso(str(run.get("createdAt", "")))
        if created is not None and created.timestamp() >= cutoff:
            candidates.append(run)
    return (
        max(candidates, key=lambda run: run.get("createdAt", ""))
        if candidates
        else None
    )


def wait_for_run(repo: str, run_id: int, timeout: int) -> dict[str, Any]:
    deadline = time.time() + timeout
    last_status = ""
    while time.time() < deadline:
        data = gh_json(
            [
                "run",
                "view",
                str(run_id),
                "-R",
                repo,
                "--json",
                "status,conclusion,url",
            ]
        )
        status = str(data.get("status", ""))
        if status != last_status:
            print(f"CodeQL run {run_id}: {status}", file=sys.stderr)
            last_status = status
        if status == "completed":
            if data.get("conclusion") != "success":
                raise CodeQLCommitError(
                    f"CodeQL run {run_id} concluded {data.get('conclusion')!r}: {data.get('url')}"
                )
            return data
        time.sleep(POLL_INTERVAL)
    raise CodeQLCommitError(f"Timed out waiting for CodeQL run {run_id}.")


def find_run(
    repo: str,
    workflow: str,
    sha: str,
    *,
    dispatched_at: float | None,
    timeout: int = RUN_LOOKUP_TIMEOUT,
) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = find_run_for_sha(
            list_runs(repo, workflow), sha, dispatched_at=dispatched_at
        )
        if run is not None:
            return run
        time.sleep(POLL_INTERVAL)
    raise CodeQLCommitError(
        "The workflow was dispatched, but no matching run appeared in Actions."
    )


def download_artifact(repo: str, run_id: int, artifact: str, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    run_gh(
        [
            "run",
            "download",
            str(run_id),
            "-R",
            repo,
            "-n",
            artifact,
            "-D",
            str(destination),
        ]
    )


def _first_location(result: dict[str, Any]) -> tuple[str, int | None, int | None]:
    locations = result.get("locations") or []
    if not locations:
        return "", None, None
    physical = locations[0].get("physicalLocation") or {}
    artifact = physical.get("artifactLocation") or {}
    region = physical.get("region") or {}
    path = artifact.get("uri") or ""
    start = region.get("startLine")
    end = region.get("endLine")
    return (
        str(path),
        int(start) if isinstance(start, int) else None,
        int(end) if isinstance(end, int) else None,
    )


def normalize_sarif(
    sarif_files: Iterable[Path],
    *,
    repo: str,
    sha: str,
    ref: str,
    run: dict[str, Any],
) -> dict[str, Any]:
    """Convert SARIF files into a compact commit-level summary."""
    results: list[dict[str, Any]] = []
    files: list[str] = []

    for path in sorted(sarif_files):
        files.append(path.name)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CodeQLCommitError(f"Invalid SARIF file {path}: {exc}") from exc
        for run_data in data.get("runs") or []:
            tool_data = run_data.get("tool") or {}
            tool = (tool_data.get("driver") or {}).get("name") or path.stem
            rules: dict[str, dict[str, Any]] = {}
            for rule in (tool_data.get("driver") or {}).get("rules") or []:
                if rule.get("id"):
                    rules[str(rule["id"])] = rule
            for extension in tool_data.get("extensions") or []:
                for rule in extension.get("rules") or []:
                    if rule.get("id"):
                        rules[str(rule["id"])] = rule

            for result in run_data.get("results") or []:
                rule_id = (
                    result.get("ruleId")
                    or (result.get("rule") or {}).get("id")
                    or "unknown"
                )
                rule_properties = rules.get(str(rule_id), {}).get("properties") or {}
                level = (
                    result.get("level")
                    or rule_properties.get("problem.severity")
                    or "unknown"
                )
                security_severity = result.get("properties", {}).get(
                    "security-severity"
                ) or rule_properties.get("security-severity")
                try:
                    security_severity_value = float(security_severity)
                except (TypeError, ValueError):
                    security_severity_value = None
                message = (result.get("message") or {}).get("text") or ""
                file_path, start_line, end_line = _first_location(result)
                results.append(
                    {
                        "ruleId": str(rule_id),
                        "level": str(level),
                        "securitySeverity": security_severity_value,
                        "message": str(message),
                        "path": file_path,
                        "startLine": start_line,
                        "endLine": end_line,
                        "tool": str(tool),
                        "language": path.stem,
                    }
                )

    results.sort(
        key=lambda item: (item["path"], item["startLine"] or 0, item["ruleId"])
    )
    by_level = Counter(item["level"] for item in results)
    by_rule = Counter(item["ruleId"] for item in results)
    return {
        "repo": repo,
        "sha": sha,
        "ref": ref,
        "run": {
            "id": run.get("databaseId") or run.get("id"),
            "url": run.get("url"),
            "createdAt": run.get("createdAt"),
            "conclusion": run.get("conclusion"),
        },
        "generatedAt": utc_now(),
        "sarifFiles": files,
        "totals": {
            "results": len(results),
            "byLevel": dict(sorted(by_level.items())),
            "byRule": dict(sorted(by_rule.items())),
        },
        "results": results,
    }


def format_summary(summary: dict[str, Any]) -> str:
    totals = summary["totals"]
    levels = (
        ", ".join(f"{key}={value}" for key, value in totals["byLevel"].items())
        or "none"
    )
    lines = [
        f"CodeQL commit {summary['sha']} ({summary['run'].get('url')})",
        f"Results: {totals['results']} ({levels})",
    ]
    if totals["byRule"]:
        lines.append("By rule:")
        for rule, count in sorted(
            totals["byRule"].items(), key=lambda item: (-item[1], item[0])
        ):
            lines.append(f"  {count:3d}  {rule}")
    if summary["results"]:
        lines.append("Findings:")
        for item in summary["results"]:
            location = item["path"] or "<unknown>"
            if item["startLine"]:
                location += f":{item['startLine']}"
            lines.append(f"  {location}  {item['ruleId']}  {item['message'][:100]}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run CodeQL on the public GitHub mirror for a specific commit."
    )
    parser.add_argument(
        "--repo",
        default=DEFAULT_REPO,
        help=f"Mirror repository (default: {DEFAULT_REPO})",
    )
    parser.add_argument(
        "--sha", help="Commit SHA to analyze (default: current Git HEAD)"
    )
    parser.add_argument(
        "--ref",
        default=DEFAULT_REF,
        help=f"Mirror default branch (default: {DEFAULT_REF})",
    )
    parser.add_argument(
        "--workflow",
        default=DEFAULT_WORKFLOW,
        help=f"Workflow file (default: {DEFAULT_WORKFLOW})",
    )
    parser.add_argument(
        "--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="Cache directory"
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help="Seconds to wait for CodeQL",
    )
    parser.add_argument(
        "--force", action="store_true", help="Ignore an existing cached result"
    )
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        sha = resolve_mirror_commit(args.repo, args.sha or git_head())
        require_workflow(args.repo, args.workflow)

        if not args.force:
            cached = load_cached_summary(args.cache_dir, sha)
            if cached is not None:
                print(
                    format_summary(cached)
                    if not args.json
                    else json.dumps(cached, indent=2)
                )
                return 0

        target = cache_dir(args.cache_dir, sha)
        if args.force and target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)

        print(
            f"Dispatching {args.workflow} for {sha} on {args.repo}...", file=sys.stderr
        )
        dispatched_at = dispatch_workflow(args.repo, args.workflow, args.ref, sha)
        run = find_run(args.repo, args.workflow, sha, dispatched_at=dispatched_at)
        run_id = int(run["databaseId"])
        run = wait_for_run(args.repo, run_id, args.timeout)
        run["databaseId"] = run_id

        artifact = f"codeql-sarif-{sha}"
        raw_dir = target / "raw"
        print(f"Downloading {artifact}...", file=sys.stderr)
        download_artifact(args.repo, run_id, artifact, raw_dir)
        summary = normalize_sarif(
            raw_dir.rglob("*.sarif"),
            repo=args.repo,
            sha=sha,
            ref=args.ref,
            run=run,
        )
        summary_path = target / "summary.json"
        summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(
            format_summary(summary) if not args.json else json.dumps(summary, indent=2)
        )
        print(f"Cached in {target}", file=sys.stderr)
        return 0
    except CodeQLCommitError as exc:
        print(f"codeql-commit: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
