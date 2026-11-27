#!/usr/bin/env python3
"""Check that all generated documentation surfaces are current.

Supported generators:
- llms: scripts/generate_llms_txt.py --check
- bench-results: deepwiki-bench results index --check (phased in when results module is active)
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def find_bench_python(repo: Path) -> Path | None:
    """Find the venv python interpreter across Windows and POSIX."""
    candidates = [
        repo / "api" / ".venv" / "Scripts" / "python.exe",
        repo / "api" / ".venv" / "bin" / "python",
        repo / ".venv" / "Scripts" / "python.exe",
        repo / ".venv" / "bin" / "python",
    ]
    for c in candidates:
        if c.is_file():
            return c
    # If the current interpreter has deepwiki_bench available, use it
    try:
        import deepwiki_bench  # noqa: F401
        return Path(sys.executable)
    except ImportError:
        pass
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check generated documentation freshness.")
    parser.add_argument("--repo", type=Path, default=None, help="Repository root path.")
    parser.add_argument("--strict", action="store_true", help="Fail if bench virtualenv is not found.")
    args = parser.parse_args(argv)

    repo = args.repo or REPO_ROOT

    generators: list[tuple[str, list[str]]] = [
        ("llms", [sys.executable, str(repo / "scripts" / "generate_llms_txt.py"), "--check", "--repo", str(repo)]),
    ]

    bench_py = find_bench_python(repo)
    if bench_py:
        # Check if deepwiki_bench.results exists before adding to prevent CI deadlock during phased rollout
        results_module = repo / "bench" / "deepwiki_bench" / "results.py"
        if results_module.exists():
            generators.append(
                ("bench-results", [str(bench_py), "-m", "deepwiki_bench.cli", "results", "index", "--check", "--root", str(repo / "docs" / "bench-results")])
            )
    else:
        msg = "WARNING: deepwiki-bench virtualenv not found; skipping bench-results index check."
        if args.strict or os.environ.get("CI"):
            print(f"ERROR: {msg} In CI or strict mode, this is required.", file=sys.stderr)
            return 1
        print(msg, file=sys.stderr)

    failed = False
    for name, cmd in generators:
        proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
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
