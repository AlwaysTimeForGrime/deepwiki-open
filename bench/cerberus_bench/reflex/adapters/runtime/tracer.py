"""Isolated runtime trace capture adapter."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

#: How far a decorator block may push ``co_firstlineno`` above the ``def`` line.
LINE_TOLERANCE = 15


def capture_trace(root: Path, workload: list[str]) -> tuple[list[dict[str, Any]], int]:
    """Run the isolated tracer and return observations plus workload exit code."""
    with tempfile.TemporaryDirectory() as temporary:
        out = Path(temporary) / "trace.json"
        tracer = [
            sys.executable,
            "-m",
            "cerberus_bench.reflex._tracer",
            "--root",
            str(root),
            "--out",
            str(out),
            "--",
            *workload,
        ]
        print(f"=== trace {' '.join(workload)}", flush=True)
        result = subprocess.run(tracer, cwd=root, check=False, timeout=600)
        if not out.is_file():
            raise SystemExit(f"tracer failed with exit {result.returncode}")
        return json.loads(out.read_text(encoding="utf-8")), result.returncode


__all__ = ["LINE_TOLERANCE", "capture_trace"]
