"""Run the moon unit tier from Git's pre-push hook."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import TextIO


def build_command() -> list[str]:
    return ["moon", "run", ":test-unit"]


def main(
    argv: list[str] | None = None,
    stdin: TextIO | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    # Git appends the remote name/URL and pipes refs; drain both so moon
    # does not receive them as arguments or see a blocked stdin.
    (stdin or sys.stdin).read()
    try:
        return run(build_command(), check=False).returncode
    except FileNotFoundError:
        print(
            "moon is not on PATH; install moon, then run `moon run root:install-hooks`.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
