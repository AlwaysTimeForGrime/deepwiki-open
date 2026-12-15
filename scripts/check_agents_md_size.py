#!/usr/bin/env python3
"""Fail when a tracked AGENTS.md would be truncated when an agent loads it.

Ancestry chain loading:
When an agent starts in a directory, it receives every AGENTS.md from the repository root
down to that directory as ONE project context block.
The caps:
- ROOT_MAX_CHARS: The root AGENTS.md alone must not exceed this size (so area files have room).
- CHAIN_MAX_CHARS: The cumulative sum of all AGENTS.md files along any root-to-leaf path must not exceed this.
- HINT_MAX_CHARS: Any individual non-root AGENTS.md must not exceed this size.

All line endings are normalized to LF before character counting to avoid cross-platform drift.
Zero external dependencies: uses Python standard library only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT_MAX_CHARS = 12_100
CHAIN_MAX_CHARS = 30_600
HINT_MAX_CHARS = 32_000


def tracked_agents_files(repo: Path) -> list[str]:
    """Find tracked AGENTS.md files that still exist in the working tree."""
    proc = subprocess.run(
        ["git", "ls-files", "-z", "--", "AGENTS.md", "*/AGENTS.md"],
        cwd=repo,
        capture_output=True,
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    raw = proc.stdout.decode("utf-8").split("\0")
    return sorted(rel for rel in filter(None, raw) if (repo / rel).is_file())


def chain_for(rel: str, all_files: set[str]) -> list[str]:
    """Return every ancestor AGENTS.md from root down to rel, root first."""
    p = PurePosixPath(rel)
    ancestors: list[str] = []
    for parent in p.parents:
        cand = "AGENTS.md" if str(parent) == "." else f"{parent}/AGENTS.md"
        if cand in all_files and cand != rel:
            ancestors.append(cand)
    ancestors.reverse()
    ancestors.append(rel)
    return ancestors


def check(repo: Path) -> list[str]:
    """Return list of human-readable cap violation messages, empty if all pass."""
    tracked = tracked_agents_files(repo)
    all_set = set(tracked)

    sizes: dict[str, int] = {}
    for rel in tracked:
        content = (repo / rel).read_text(encoding="utf-8-sig")
        # Normalize CRLF -> LF so character count is deterministic across OSes
        normalized = content.replace("\r\n", "\n")
        sizes[rel] = len(normalized)

    violations: list[str] = []
    for rel, size in sorted(sizes.items()):
        cap = ROOT_MAX_CHARS if rel == "AGENTS.md" else HINT_MAX_CHARS
        if size > cap:
            violations.append(f"{rel}: {size:,} chars > {cap:,} cap")

        chain = chain_for(rel, all_set)
        chain_sum = sum(sizes[f] for f in chain)
        if len(chain) > 1 and chain_sum > CHAIN_MAX_CHARS:
            chain_str = " + ".join(chain)
            violations.append(f"{chain_str}: {chain_sum:,} chars > {CHAIN_MAX_CHARS:,} chain cap")

    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check AGENTS.md individual and chain size caps.")
    parser.add_argument("--repo", type=Path, default=None, help="Repository root path.")
    args = parser.parse_args(argv)

    repo = args.repo or Path(__file__).resolve().parent.parent
    violations = check(repo)
    if violations:
        for v in violations:
            print(f"ERROR: {v}", file=sys.stderr)
        print(
            "Remedy: Move long-form guides, schemas, or result tables into docs/ or INDEX.md instead of raising caps.",
            file=sys.stderr,
        )
        return 1

    print("All AGENTS.md files and chains are within size caps.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
