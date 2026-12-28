"""Stdlib-only JSON-lines worker for runtime signature/type inference.

Protocol: one ``{"qn": "..."}`` object per stdin line; one JSON result per
stdout line. Runs under whatever interpreter ``runtime_sig --python`` was
given, importing sibling ``_probe_impl`` by directory path so the bench
environment does not need to be installed in the target interpreter.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from typing import cast


def _load_probe() -> Callable[[str], dict[str, object]]:
    spec = importlib.util.spec_from_file_location(
        "_probe_impl", Path(__file__).resolve().parent / "_probe_impl.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("cannot locate sibling _probe_impl.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast(Callable[[str], dict[str, object]], module.probe)


probe = _load_probe()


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
