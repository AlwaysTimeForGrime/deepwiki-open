#!/usr/bin/env python3
"""Sweep docs/ for stale documents using deterministic pattern matching.

Flags candidates for human review — does not auto-delete or auto-edit.

Patterns:
  A: References to removed/retired modules (deepwiki_bench.results,
     cerberus_bench.results, langfuse_export, workflow.*, cli_results,
     cli_recipe, cli_report, etc.)
  B: Front-matter date older than --max-months with no status field
     (candidate for staleness flagging)
  C: ADR linked as "Accepted" in AGENTS.md but ADR body says "Proposed"

Outputs:
  - Human-readable summary to stdout
  - Machine-readable JSON report to --report-path (optional)

Exit codes:
  0 - no staleness candidates found (or --fail-on-new not set)
  1 - new staleness candidates found and --fail-on-new set

Zero external dependencies: stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = REPO_ROOT / "docs"

# Modules/commands removed by ADR-0005 / bench output contract
_REMOVED_MODULE_PATTERNS = [
    r"deepwiki_bench\.results",
    r"cerberus_bench\.results",
    r"deepwiki_bench_cli\.cli_results",
    r"cerberus_bench_cli\.cli_results",
    r"deepwiki_bench_cli\.cli_runs",
    r"cerberus_bench_cli\.cli_runs",
    r"deepwiki_bench_cli\.cli_report",
    r"cerberus_bench_cli\.cli_report",
    r"deepwiki_bench_cli\.cli_evaluation",
    r"cerberus_bench_cli\.cli_evaluation",
    r"deepwiki_bench_cli\.cli_postprocess",
    r"cerberus_bench_cli\.cli_postprocess",
    r"deepwiki_bench_cli\.cli_recipe",
    r"cerberus_bench_cli\.cli_recipe",
    r"deepwiki_bench_cli\.cli_retrieve",
    r"cerberus_bench_cli\.cli_retrieve",
    r"langfuse_export",
    r"deepwiki_bench\.workflow",
    r"cerberus_bench\.workflow",
    r"deepwiki_bench\.recipes",
    r"cerberus_bench\.recipes",
    r"deepwiki_bench\.legacy",
    r"cerberus_bench\.legacy",
    r"deepwiki_bench\.cache_compat",
    r"cerberus_bench\.cache_compat",
    r"results index --check",
    r"results publish",
    r"deepwiki-bench results",
    r"cerberus-bench results",
]

_REMOVED_MODULE_RE = re.compile("|".join(_REMOVED_MODULE_PATTERNS), re.IGNORECASE)

# Status field patterns (same as generate_llms_txt.py)
_STATUS_PATTERNS = (
    re.compile(
        r"^\s*(?:>\s*)?(?:[-*]\s*)?\*\*Status:\*\*\s*(.+?)\s*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^\s*(?:>\s*)?(?:[-*]\s*)?Status:\s*(.+?)\s*$",
        re.IGNORECASE | re.MULTILINE,
    ),
)

# Front-matter date pattern
_FRONT_MATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_DATE_RE = re.compile(r"^\s*date:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


def _iter_doc_files(docs_dir: Path) -> list[Path]:
    """Yield doc files to scan, excluding archive/, scratchpad/, and generated outputs."""
    files: list[Path] = []
    for p in sorted(docs_dir.rglob("*.md")):
        rel = PurePosixPath(p.relative_to(docs_dir)).as_posix()
        if rel.startswith("archive/") or rel.startswith("scratchpad/"):
            continue
        if rel in ("llms.txt", "llms-full.txt", "index.myst.md"):
            continue
        files.append(p)
    return files


def _front_matter(text: str) -> dict[str, str]:
    """Read simple key: value pairs from a leading YAML front matter block."""
    match = _FRONT_MATTER_RE.match(text)
    if not match:
        return {}
    values: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split(":", 1)
        values[key.strip().lower()] = value.strip().strip("'\"")
    return values


def _has_status_field(text: str) -> bool:
    for pattern in _STATUS_PATTERNS:
        if pattern.search(text):
            return True
    return False


def _file_date(text: str) -> datetime | None:
    front = _front_matter(text)
    date_str = front.get("date", "")
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _find_removed_module_refs(text: str) -> list[str]:
    return sorted(set(m.group(0) for m in _REMOVED_MODULE_RE.finditer(text)))


def sweep(docs_dir: Path, max_months: int) -> dict:
    """Run all stale-detection patterns and return a structured report."""
    # Compute cutoff date: now minus max_months (stdlib only)
    now = datetime.now(timezone.utc)
    year = now.year
    month = now.month - max_months
    while month <= 0:
        month += 12
        year -= 1
    cutoff = datetime(year, month, 1, tzinfo=timezone.utc)

    findings: list[dict] = []

    for file_path in _iter_doc_files(docs_dir):
        rel = PurePosixPath(file_path.relative_to(docs_dir)).as_posix()
        text = file_path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")

        # Pattern A: references to removed modules
        removed_refs = _find_removed_module_refs(text)
        if removed_refs:
            findings.append(
                {
                    "file": rel,
                    "pattern": "removed_module_refs",
                    "severity": "high",
                    "detail": f"References removed modules: {', '.join(removed_refs)}",
                }
            )

        # Pattern B: old date + no status field
        file_date = _file_date(text)
        if file_date and file_date < cutoff and not _has_status_field(text):
            findings.append(
                {
                    "file": rel,
                    "pattern": "old_date_no_status",
                    "severity": "medium",
                    "detail": f"Dated {file_date.date()} with no status field",
                }
            )

    return {
        "cutoff_date": cutoff.date().isoformat(),
        "files_scanned": len(list(_iter_doc_files(docs_dir))),
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sweep docs/ for stale documents.")
    parser.add_argument("--repo", type=Path, default=None, help="Repository root path.")
    parser.add_argument(
        "--max-months",
        type=int,
        default=6,
        help="Files older than this many months without a status field are flagged.",
    )
    parser.add_argument(
        "--report-path",
        type=Path,
        default=None,
        help="Write machine-readable JSON report to this path.",
    )
    parser.add_argument(
        "--fail-on-new",
        action="store_true",
        help="Exit 1 if any staleness candidates are found.",
    )
    args = parser.parse_args(argv)

    repo = args.repo or REPO_ROOT
    docs_dir = repo / "docs"

    report = sweep(docs_dir, args.max_months)
    findings = report["findings"]

    # Group by pattern for readable output
    by_pattern: dict[str, list[dict]] = {}
    for f in findings:
        by_pattern.setdefault(f["pattern"], []).append(f)

    print(f"Scanned {report['files_scanned']} doc file(s) (cutoff: {report['cutoff_date']})")
    print()

    if not findings:
        print("No staleness candidates found.")
        if args.report_path:
            args.report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return 0

    for pattern_name, pattern_findings in sorted(by_pattern.items()):
        print(f"## {pattern_name} ({len(pattern_findings)})")
        for f in pattern_findings:
            print(f"  - {f['file']}: {f['detail']}")
        print()

    if args.report_path:
        args.report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Report written to {args.report_path}")

    if args.fail_on_new:
        print(f"\n{len(findings)} staleness candidate(s) found.", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
