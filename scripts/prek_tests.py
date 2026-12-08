"""Run the repository test gate from prek."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

# Git sets these for hook processes. Leaving them in place makes the tests'
# temporary repositories resolve to the parent repository instead of their own
# temporary directories.
GIT_HOOK_ENVIRONMENT = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
    "GIT_QUARANTINE_PATH",
)


def find_moon() -> str | None:
    """Return the Moon CLI path, preferring PATH and falling back to the user install."""
    executable = shutil.which("moon")
    if executable:
        return executable

    names = ("moon.exe", "moon") if os.name == "nt" else ("moon",)
    for name in names:
        candidate = Path.home() / ".moon" / "bin" / name
        if candidate.is_file():
            return str(candidate)
    return None


def clean_git_hook_environment() -> dict[str, str]:
    """Return the process environment without Git's hook-local repository state."""
    environment = os.environ.copy()
    for name in GIT_HOOK_ENVIRONMENT:
        environment.pop(name, None)
    return environment


def main() -> int:
    moon = find_moon()
    if moon is None:
        print(
            "prek: Moon was not found. Add ~/.moon/bin to PATH or install Moon.",
            file=sys.stderr,
        )
        return 1

    repo_root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [moon, "run", "root:tests"],
        cwd=repo_root,
        env=clean_git_hook_environment(),
        check=False,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
