"""Minimal child helper for testing ``measure_isolated`` failure and timeout paths."""

from __future__ import annotations

import os
import sys
import time


def main() -> int:
    mode = os.environ.get("REFLEX_TEST_PROBE_MODE", "fail")
    if mode == "sleep":
        time.sleep(10.0)
        return 0
    sys.stderr.write("child-probe-failure-sentinel\n")
    sys.stderr.flush()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
