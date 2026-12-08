"""Run Deptry for the API and bench projects."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

PROJECTS = (
    ("api", "api/pyproject.toml"),
    ("bench", "bench/pyproject.toml"),
)


def build_commands() -> list[list[str]]:
    """Return the per-project Deptry commands."""
    return [
        ["deptry", project, "--config", config, "--no-ansi"]
        for project, config in PROJECTS
    ]


def main() -> int:
    if shutil.which("deptry") is None:
        print("deptry: Deptry was not found on PATH.", file=sys.stderr)
        return 2

    root = Path(__file__).resolve().parents[1]
    for command in build_commands():
        print(f"+ {' '.join(command)}")
        result = subprocess.run(command, cwd=root, check=False)
        if result.returncode != 0:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
