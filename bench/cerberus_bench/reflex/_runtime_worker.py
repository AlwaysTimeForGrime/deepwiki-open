"""JSON-lines worker for runtime signature/type inference.

Protocol: one ``{"qn": "..."}`` object per stdin line; one JSON result per
stdout line. Runs under whatever interpreter ``runtime_sig --python`` was
given, so it must not import anything from the bench environment beyond
``runtime_probe`` — which it locates by path, not by installation.

Importing a module executes its top-level code; that is inherent to runtime
inference and is why this runs in a disposable subprocess rather than the
graph writer's process.
"""

from __future__ import annotations

import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

# This file lives in <repo>/bench/cerberus_bench/reflex/ — put bench/ on the
# path so ``cerberus_bench.reflex.runtime_probe`` imports under any Python.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# pyrefly: ignore[missing-import] - resolved by sys.path bootstrap at runtime
from cerberus_bench.reflex.runtime_probe import probe  # noqa: E402


def main() -> int:
    """Serve probe requests until stdin closes."""
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            qn = json.loads(line)["qn"]
            with redirect_stdout(sys.stderr):
                result = {"qn": qn, **probe(qn)}
        except Exception as exc:  # a bad request must not kill the worker
            result = {"qn": line, "runtime_status": f"worker-error: {exc}"}
        out.write(json.dumps(result) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
