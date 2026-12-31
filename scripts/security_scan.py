"""Run the repository's local and SBOM-based security scanners."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SEVERITIES = ("critical", "high", "medium", "low", "unknown")
SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "unknown": 0}
DEFAULT_TOOLS = ("betterleaks", "syft", "grype", "trivy", "osv")
TOOL_EXECUTABLES = {
    "betterleaks": "betterleaks",
    "syft": "syft",
    "grype": "grype",
    "trivy": "trivy",
    "osv": "osv-scanner",
}
VERSION_COMMANDS = {
    "betterleaks": ["--version"],
    "syft": ["version"],
    "grype": ["version"],
    "trivy": ["--version"],
    "osv": ["--version"],
}
TRIVY_SKIP_DIRS = (
    ".git",
    ".moon",
    ".security",
    ".worktrees",
    "_build",
    "bench/.venv",
    "reflex/.venv",
    "training/.venv",
    "inference/.venv",
    "certs",
    "node_modules",
)
SYFT_EXCLUDES = (
    "./.git/**",
    "./.moon/**",
    "./.security/**",
    "./.worktrees/**",
    "./_build/**",
    "./bench/.venv/**",
    "./reflex/.venv/**",
    "./training/.venv/**",
    "./inference/.venv/**",
    "./certs/**",
    "./node_modules/**",
)


class SecurityScanError(RuntimeError):
    """Raised when a scanner cannot produce a usable report."""


def empty_counts() -> dict[str, int]:
    return {severity: 0 for severity in SEVERITIES}


def add_severity(counts: dict[str, int], value: Any) -> str:
    severity = str(value or "unknown").lower()
    if severity not in counts:
        severity = "unknown"
    counts[severity] += 1
    return severity


def _sample(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if value is not None}


def normalize_grype(payload: dict[str, Any]) -> dict[str, Any]:
    counts = empty_counts()
    findings: list[dict[str, Any]] = []
    for match in payload.get("matches") or []:
        vulnerability = match.get("vulnerability") or {}
        severity = add_severity(counts, vulnerability.get("severity"))
        artifact = match.get("artifact") or {}
        findings.append(
            _sample(
                {
                    "severity": severity,
                    "id": vulnerability.get("id"),
                    "package": artifact.get("name"),
                    "version": artifact.get("version"),
                    "type": artifact.get("type"),
                }
            )
        )
    return {"counts": counts, "findings": findings}


def _trivy_severity(
    items: Iterable[dict[str, Any]],
    counts: dict[str, int],
    findings: list[dict[str, Any]],
    target: str | None,
    kind: str,
) -> None:
    for item in items:
        severity = add_severity(counts, item.get("Severity"))
        findings.append(
            _sample(
                {
                    "severity": severity,
                    "kind": kind,
                    "id": item.get("VulnerabilityID")
                    or item.get("RuleID")
                    or item.get("ID"),
                    "target": target,
                    "title": item.get("Title") or item.get("Description"),
                    "package": item.get("PkgName"),
                }
            )
        )


def normalize_trivy(payload: dict[str, Any]) -> dict[str, Any]:
    counts = empty_counts()
    findings: list[dict[str, Any]] = []
    for result in payload.get("Results") or []:
        target = result.get("Target")
        _trivy_severity(
            result.get("Vulnerabilities") or [],
            counts,
            findings,
            target,
            "vulnerability",
        )
        _trivy_severity(result.get("Secrets") or [], counts, findings, target, "secret")
        _trivy_severity(
            result.get("Misconfigurations") or [],
            counts,
            findings,
            target,
            "misconfiguration",
        )
    return {"counts": counts, "findings": findings}


def _cvss_severity(score: Any) -> str:
    try:
        value = float(score)
    except (TypeError, ValueError):
        return "unknown"
    if value >= 9.0:
        return "critical"
    if value >= 7.0:
        return "high"
    if value >= 4.0:
        return "medium"
    if value > 0:
        return "low"
    return "unknown"


def _osv_severity(vulnerability: dict[str, Any]) -> str:
    database = vulnerability.get("database_specific") or {}
    for candidate in (
        database.get("severity"),
        (vulnerability.get("ecosystem_specific") or {}).get("severity"),
    ):
        if isinstance(candidate, str) and candidate:
            return candidate

    for entry in vulnerability.get("severity") or []:
        if not isinstance(entry, dict):
            continue
        score = entry.get("score")
        if isinstance(score, str) and score.startswith("CVSS:"):
            continue
        severity = _cvss_severity(score)
        if severity != "unknown":
            return severity
    return "unknown"


def normalize_osv(payload: dict[str, Any]) -> dict[str, Any]:
    counts = empty_counts()
    findings: list[dict[str, Any]] = []
    for result in payload.get("results") or []:
        for package in result.get("packages") or []:
            package_info = package.get("package") or {}
            for vulnerability in package.get("vulnerabilities") or []:
                severity = add_severity(counts, _osv_severity(vulnerability))
                findings.append(
                    _sample(
                        {
                            "severity": severity,
                            "id": vulnerability.get("id"),
                            "package": package_info.get("name"),
                            "version": package_info.get("version"),
                            "summary": vulnerability.get("summary"),
                        }
                    )
                )
    return {"counts": counts, "findings": findings}


def normalize_betterleaks(payload: Any) -> dict[str, Any]:
    counts = empty_counts()
    findings: list[dict[str, Any]] = []
    if not isinstance(payload, list):
        raise SecurityScanError("Betterleaks report was not a JSON array.")
    for item in payload:
        if not isinstance(item, dict):
            continue
        confidence = str(
            (item.get("Attributes") or {}).get("confidence") or "high"
        ).lower()
        severity = confidence if confidence in counts else "unknown"
        add_severity(counts, severity)
        findings.append(
            _sample(
                {
                    "severity": severity,
                    "id": item.get("RuleID"),
                    "file": item.get("File"),
                    "line": item.get("StartLine"),
                    "description": item.get("Description"),
                }
            )
        )
    return {"counts": counts, "findings": findings}


def normalize_syft(payload: dict[str, Any]) -> dict[str, Any]:
    components = payload.get("components") or []
    return {"packages": len(components), "counts": empty_counts(), "findings": []}


def count_findings(counts: dict[str, int]) -> int:
    return sum(value for severity, value in counts.items() if severity != "unknown")


def gate_failed(tool_results: dict[str, dict[str, Any]], fail_on: str) -> bool:
    if fail_on == "none":
        return False
    threshold = SEVERITY_RANK[fail_on]
    for result in tool_results.values():
        counts = result.get("counts") or {}
        for severity, count in counts.items():
            if count and SEVERITY_RANK.get(severity, 0) >= threshold:
                return True
    return False


def _tool_version(name: str) -> str | None:
    command = [TOOL_EXECUTABLES[name], *VERSION_COMMANDS[name]]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except OSError:
        return None
    output = (result.stdout or result.stderr or "").strip().splitlines()
    return output[0].strip() if output else None


def _write_log(path: Path, stdout: str, stderr: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = ""
    if stdout:
        text += f"[stdout]\n{stdout}\n"
    if stderr:
        text += f"[stderr]\n{stderr}\n"
    path.write_text(text, encoding="utf-8")


def run_command(
    command: list[str],
    *,
    cwd: Path,
    timeout: int,
    log_path: Path,
    stdout_path: Path | None = None,
) -> int:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SecurityScanError(
            f"Timed out after {timeout}s: {' '.join(command)}"
        ) from exc
    _write_log(log_path, result.stdout or "", result.stderr or "")
    if stdout_path is not None:
        stdout_path.write_text(result.stdout or "", encoding="utf-8")
    return result.returncode


def run_scanner(
    name: str,
    command: list[str],
    *,
    cwd: Path,
    output_dir: Path,
    timeout: int,
    report_path: Path,
    stdout_report: bool = False,
) -> dict[str, Any]:
    log_path = output_dir / "logs" / f"{name}.log"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    if report_path.exists():
        report_path.unlink()
    start = time.monotonic()
    try:
        returncode = run_command(
            command,
            cwd=cwd,
            timeout=timeout,
            log_path=log_path,
            stdout_path=report_path if stdout_report else None,
        )
    except SecurityScanError as exc:
        return {
            "status": "error",
            "returncode": None,
            "duration": round(time.monotonic() - start, 2),
            "report": str(report_path),
            "error": str(exc),
        }
    if not report_path.is_file() or report_path.stat().st_size == 0:
        return {
            "status": "error",
            "returncode": returncode,
            "duration": round(time.monotonic() - start, 2),
            "report": str(report_path),
            "error": f"{name} produced no report",
        }
    return {
        "status": "ok",
        "returncode": returncode,
        "duration": round(time.monotonic() - start, 2),
        "report": str(report_path),
    }


def parse_report(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SecurityScanError(f"Invalid JSON in {path}: {exc}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run Betterleaks, Syft, Grype, Trivy, and OSV-Scanner."
    )
    parser.add_argument(
        "--root", type=Path, default=Path("."), help="Repository root to scan"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(".security/security"),
        help="Report directory",
    )
    parser.add_argument(
        "--fail-on",
        choices=("none", "low", "medium", "high", "critical"),
        default="high",
        help="Fail on findings at or above this severity",
    )
    parser.add_argument(
        "--timeout", type=int, default=900, help="Per-tool timeout in seconds"
    )
    parser.add_argument(
        "--skip", action="append", choices=DEFAULT_TOOLS, default=[], help="Skip a tool"
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use cached vulnerability databases where supported",
    )
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    reports = {
        "betterleaks": output_dir / "betterleaks.json",
        "sbom": output_dir / "sbom.cdx.json",
        "grype": output_dir / "grype.json",
        "trivy": output_dir / "trivy.json",
        "osv": output_dir / "osv.json",
    }
    skipped = set(args.skip)
    tools: dict[str, dict[str, Any]] = {}

    for name in DEFAULT_TOOLS:
        executable = TOOL_EXECUTABLES[name]
        if shutil.which(executable) is None:
            tools[name] = {"status": "error", "error": f"{executable} was not found on PATH"}
            continue
        if name in skipped:
            tools[name] = {"status": "skipped", "reason": "requested with --skip"}
            continue

        if name == "betterleaks":
            command = [
                "betterleaks",
                "dir",
                str(root),
                "--report-format",
                "json",
                "--report-path",
                str(reports["betterleaks"]),
                "--redact",
                "--no-banner",
            ]
            result = run_scanner(
                "betterleaks",
                command,
                cwd=root,
                output_dir=output_dir,
                timeout=args.timeout,
                report_path=reports["betterleaks"],
            )
            if result["status"] == "ok":
                result.update(
                    normalize_betterleaks(parse_report(reports["betterleaks"]))
                )
        elif name == "syft":
            command = ["syft", f"dir:{root}", "-o", "cyclonedx-json"]
            for pattern in SYFT_EXCLUDES:
                command.extend(["--exclude", pattern])
            result = run_scanner(
                "syft",
                command,
                cwd=root,
                output_dir=output_dir,
                timeout=args.timeout,
                report_path=reports["sbom"],
                stdout_report=True,
            )
            if result["status"] == "ok":
                result.update(normalize_syft(parse_report(reports["sbom"])))
        elif name == "grype":
            if "syft" in skipped or tools.get("syft", {}).get("status") != "ok":
                result = {"status": "skipped", "reason": "requires a Syft SBOM"}
            else:
                command = [
                    "grype",
                    f"sbom:{reports['sbom']}",
                    "-o",
                    "json",
                    "--file",
                    str(reports["grype"]),
                ]
                result = run_scanner(
                    "grype",
                    command,
                    cwd=root,
                    output_dir=output_dir,
                    timeout=args.timeout,
                    report_path=reports["grype"],
                )
                if result["status"] == "ok":
                    result.update(normalize_grype(parse_report(reports["grype"])))
        elif name == "trivy":
            command = [
                "trivy",
                "fs",
                "--scanners",
                "vuln,secret,misconfig",
                "--format",
                "json",
                "--output",
                str(reports["trivy"]),
                "--quiet",
            ]
            for directory in TRIVY_SKIP_DIRS:
                command.extend(["--skip-dirs", directory])
            if args.offline:
                command.append("--skip-db-update")
            command.append(str(root))
            result = run_scanner(
                "trivy",
                command,
                cwd=root,
                output_dir=output_dir,
                timeout=args.timeout,
                report_path=reports["trivy"],
            )
            if result["status"] == "ok":
                result.update(normalize_trivy(parse_report(reports["trivy"])))
        elif name == "osv":
            command = [
                "osv-scanner",
                "scan",
                "source",
                "-r",
                "--format",
                "json",
                "--output-file",
                str(reports["osv"]),
            ]
            if args.offline:
                command.append("--offline-vulnerabilities")
            command.append(str(root))
            result = run_scanner(
                "osv",
                command,
                cwd=root,
                output_dir=output_dir,
                timeout=args.timeout,
                report_path=reports["osv"],
            )
            if result["status"] == "ok":
                result.update(normalize_osv(parse_report(reports["osv"])))
        else:
            result = {"status": "error", "error": f"Unhandled tool {name}"}

        result["version"] = _tool_version(name)
        tools[name] = result

    gate = gate_failed(tools, args.fail_on)
    errors = [name for name, result in tools.items() if result.get("status") == "error"]
    totals = Counter()
    for result in tools.values():
        for severity, count in (result.get("counts") or {}).items():
            totals[severity] += count

    summary = {
        "generatedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "root": str(root),
        "outputDir": str(output_dir),
        "failOn": args.fail_on,
        "offline": args.offline,
        "gate": "fail" if gate else "pass",
        "errors": errors,
        "totals": dict(totals),
        "tools": tools,
        "reports": {name: str(path) for name, path in reports.items()},
    }
    summary_path = output_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"Security scan ({args.fail_on} gate)")
        for name in DEFAULT_TOOLS:
            result = tools.get(name, {})
            status = result.get("status", "unknown")
            details = []
            if name == "syft":
                details.append(f"packages={result.get('packages', 0)}")
            if result.get("counts"):
                details.extend(
                    f"{severity}={count}"
                    for severity, count in result["counts"].items()
                    if count
                )
            if result.get("error"):
                details.append(result["error"])
            print(f"  {name:12} {status:8} {' '.join(details)}")
        print(f"Gate: {'FAIL' if gate else 'PASS'} (fail-on {args.fail_on})")
        print(f"Reports: {output_dir}")

    if errors:
        return 2
    if gate:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
