#!/usr/bin/env python3
"""Check that all generated documentation surfaces are current.

Supported generator:
- llms: scripts/generate_llms_txt.py --check (also generates docs/index.myst.md)
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check generated documentation freshness.")
    parser.add_argument("--repo", type=Path, default=None, help="Repository root path.")
    args = parser.parse_args(argv)

    repo = args.repo or REPO_ROOT
    generators: list[tuple[str, list[str]]] = [
        (
            "llms",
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

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
