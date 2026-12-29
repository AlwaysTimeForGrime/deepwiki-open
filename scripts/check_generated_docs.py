#!/usr/bin/env python3
"""Check that all generated documentation surfaces are current and llms*.txt stay untracked.

Supported checks:
- sitemap: scripts/generate_llms_txt.py --check (docs/index.myst.md freshness + zero tracked *llms*.txt)
- no-tracked-llms: direct git index verification that no *llms*.txt files are committed
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def check_no_tracked_llms(repo: Path) -> list[str]:
    """Return any *llms*.txt files tracked in the Git index for repo."""
    if not (repo / ".git").exists():
        return []
    proc = subprocess.run(
        ["git", "ls-files", "-z", "--", "*llms*.txt"],
        cwd=repo,
        check=False,
        capture_output=True,
    )
    if proc.returncode != 0:
        return []
    return sorted(
        item.decode("utf-8", "surrogateescape")
        for item in proc.stdout.split(b"\0")
        if item
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check generated documentation freshness.")
    parser.add_argument("--repo", type=Path, default=None, help="Repository root path.")
    args = parser.parse_args(argv)

    repo = args.repo or REPO_ROOT
    generators: list[tuple[str, list[str]]] = [
        (
            "sitemap",
            [
                sys.executable,
                str(repo / "scripts" / "generate_llms_txt.py"),
                "--check",
                "--repo",
                str(repo),
            ],
        ),
    ]

    failed = False
    for name, cmd in generators:
        proc = subprocess.run(cmd, check=False, cwd=repo, capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"GENERATOR FAILED: {name} (exit code {proc.returncode})", file=sys.stderr)
            if proc.stdout:
                print(proc.stdout.strip(), file=sys.stderr)
            if proc.stderr:
                print(proc.stderr.strip(), file=sys.stderr)
            failed = True
        else:
            print(f"OK: {name}")

    tracked_llms = check_no_tracked_llms(repo)
    if tracked_llms:
        print(
            f"POLICY FAILED: retired *llms*.txt file(s) tracked in git: {', '.join(tracked_llms)}",
            file=sys.stderr,
        )
        failed = True
    else:
        print("OK: no-tracked-llms")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
