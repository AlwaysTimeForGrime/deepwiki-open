"""In-process call tracer: the runtime counterpart to ``calls.py``.

Runs *inside* the target interpreter — this module is spawned as
``python -m cerberus_bench.reflex._tracer`` by ``trace.py`` and then executes
the requested command (pytest or a script) under ``sys.monitoring``'s CALL
event. Every Python-level call instruction under ``--root`` is recorded as
``(caller, call-site, callee)``; C/builtin callables are skipped because
``CALLS_EXTERNAL`` already covers them statically.

Output is a JSON edge list — the tracer holds no state between runs and the
wrapper decides what to do with the rows.

    python -m cerberus_bench.reflex._tracer --root bench --out edges.json -- pytest tests -x -q
"""

from __future__ import annotations

import argparse
import dis
import json
import runpy
import sys
import types
from pathlib import Path

from .paths import REPO

# pyrefly: ignore[bad-assignment]
ROOT = ""
EDGES: dict[tuple[str | int | None, ...], int] = {}
_POSITIONS: dict[
    types.CodeType, dict[int, tuple[int | None, int | None]]
] = {}


# pyrefly: ignore[implicit-any-parameter]
def _positions(code: types.CodeType) -> dict[int, tuple[int | None, int | None]]:
    """Lazily disassemble a code object: instruction offset -> (line, col)."""
    if code not in _POSITIONS:
        table: dict[int, tuple[int | None, int | None]] = {}
        for ins in dis.get_instructions(code):
            pos = ins.positions
            table[ins.offset] = (
                pos.lineno if pos else None,
                pos.col_offset if pos else None,
            )
        _POSITIONS[code] = table
    return _POSITIONS[code]


_NORM_CACHE: dict[str, str] = {}


def _norm(path: str) -> str:
    cached = _NORM_CACHE.get(path)
    if cached is not None:
        return cached
    p = Path(path)
    if not p.is_absolute():
        p = Path.cwd() / p
    resolved = p.resolve().as_posix()
    _NORM_CACHE[path] = resolved
    return resolved


_SELF = _norm(__file__)


def _on_call(
    code: types.CodeType,
    offset: int,
    callable_: object,
    arg0: object,
) -> None:
    try:
        callee_code = getattr(callable_, "__code__", None)
        if callee_code is None or not code.co_filename or not callee_code.co_filename:
            return  # builtin / C function / class call — not a Python->Python edge
        caller_file = _norm(code.co_filename)
        callee_file = _norm(callee_code.co_filename)
        # real source files only: drops <frozen ...>, <string>, zipimporters
        if not caller_file.endswith(".py") or not callee_file.endswith(".py"):
            return
        if caller_file == _SELF or callee_file == _SELF:
            return  # don't trace the tracer
        if not caller_file.startswith(ROOT) or not callee_file.startswith(ROOT):
            return  # only edges inside the indexed tree
        line = col = None
        pos = _positions(code).get(offset)
        if pos is not None:
            line, col = pos
        key = (
            caller_file,
            code.co_name,
            code.co_firstlineno,
            line,
            col,
            callee_file,
            callee_code.co_firstlineno,
            callee_code.co_name,
        )
        EDGES[key] = EDGES.get(key, 0) + 1
    except Exception:
        return  # tracing must never break the traced program


def _install() -> None:
    tool = sys.monitoring.PROFILER_ID
    sys.monitoring.use_tool_id(tool, "reflex-trace")
    sys.monitoring.register_callback(
        tool, sys.monitoring.events.CALL, _on_call
    )
    sys.monitoring.set_events(tool, sys.monitoring.events.CALL)


def _run(cmd: list[str]) -> None:
    if cmd[0] == "pytest":
        sys.argv = ["pytest", *cmd[1:]]
        runpy.run_module("pytest", run_name="__main__", alter_sys=True)
    elif cmd[0].endswith(".py"):
        sys.argv = cmd
        runpy.run_path(cmd[0], run_name="__main__")
    else:
        raise SystemExit(f"unsupported trace target: {cmd[0]}")


def main() -> int:
    global ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    args = ap.parse_args()
    if args.cmd and args.cmd[0] == "--":
        args.cmd = args.cmd[1:]
    if not args.cmd:
        raise SystemExit("no command to trace")
    root = Path(args.root)
    if not root.is_absolute():
        root = REPO / root
    # pyrefly: ignore[bad-assignment]
    ROOT = root.resolve().as_posix()

    _install()
    try:
        _run(args.cmd)
    finally:
        tool = sys.monitoring.PROFILER_ID
        sys.monitoring.set_events(tool, sys.monitoring.events.NO_EVENTS)
        sys.monitoring.free_tool_id(tool)
        rows = [
            {
                "caller_path": k[0],
                "caller_name": k[1],
                "caller_line": k[2],
                "call_line": k[3],
                "call_col": k[4],
                "callee_path": k[5],
                "callee_line": k[6],
                "callee_name": k[7],
                "hits": v,
            }
            for k, v in EDGES.items()
        ]
        args.out.write_text(json.dumps(rows), encoding="utf-8")
        print(f"trace edges: {len(rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
