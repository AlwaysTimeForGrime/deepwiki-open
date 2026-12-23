"""Runtime signature worker adapter."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

WORKER = Path(__file__).resolve().parents[2] / "_runtime_worker.py"


def resolve_signatures(
    python: str, qualified_names: Sequence[str]
) -> dict[str, dict[str, object]]:
    """Resolve qualified names inside the isolated runtime worker."""
    results: dict[str, dict[str, object]] = {}
    proc = subprocess.run(
        [python, str(WORKER)],
        input="".join(json.dumps({"qn": qn}) + "\n" for qn in qualified_names),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        timeout=120,
    )
    for line in proc.stdout.splitlines():
        row = json.loads(line)
        qn = row.pop("qn")
        results[qn] = row
    if proc.returncode and not results:
        raise RuntimeError(
            f"runtime signature worker failed ({proc.returncode}): {proc.stderr.strip()}"
        )
    return results


worker_resolve = resolve_signatures


__all__ = ["WORKER", "resolve_signatures", "worker_resolve"]
