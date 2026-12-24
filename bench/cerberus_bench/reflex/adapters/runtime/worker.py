"""Runtime signature worker adapter.

Worker protocol: one ``{"qn": "..."}`` request per stdin line, one JSON
result per stdout line. A result line without ``qn`` that carries
``"partial": true`` explicitly marks the response as a deliberate partial
completion; anything else is a protocol violation.
"""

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
    """Resolve qualified names inside the isolated runtime worker.

    Every requested name must be answered exactly once. An incomplete
    response or a nonzero worker exit is a capture failure — unless the
    worker explicitly marked the response partial with a
    ``{"partial": true}`` line, in which case unanswered names are simply
    absent (the caller records them as unresolved).
    """
    requested = list(qualified_names)
    results: dict[str, dict[str, object]] = {}
    partial = False
    proc = subprocess.run(
        [python, str(WORKER)],
        input="".join(json.dumps({"qn": qn}) + "\n" for qn in requested),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        timeout=120,
    )
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise RuntimeError(
                f"runtime signature worker emitted malformed JSON: {line[:120]!r}"
            ) from exc
        if not isinstance(row, dict):
            raise RuntimeError("runtime signature worker emitted a non-object line")
        if "qn" not in row:
            if row.get("partial") is True:
                partial = True
                continue
            raise RuntimeError(
                f"runtime signature worker emitted an unrecognized line: {line[:120]!r}"
            )
        qn = row.pop("qn")
        if not isinstance(qn, str):
            raise RuntimeError("runtime signature worker emitted a non-string qn")
        if qn in results:
            raise RuntimeError(f"runtime signature worker answered {qn!r} twice")
        results[qn] = row
    wanted = set(requested)
    missing = [qn for qn in requested if qn not in results]
    extra = [qn for qn in results if qn not in wanted]
    # A partial marker excuses missing answers and a nonzero exit, but never
    # answers for names outside the request — those are protocol violations.
    if extra:
        raise RuntimeError(
            f"runtime signature worker returned unrequested results {extra[:3]}"
        )
    if (missing or proc.returncode != 0) and not partial:
        detail = proc.stderr.strip()
        raise RuntimeError(
            "runtime signature worker response was incomplete "
            f"(missing={missing[:3]}, exit={proc.returncode}): {detail}"
        )
    return results


worker_resolve = resolve_signatures


__all__ = ["WORKER", "resolve_signatures", "worker_resolve"]
