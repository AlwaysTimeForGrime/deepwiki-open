"""Runtime call-graph extraction: the tier-4/5 complement to ``calls.py``.

Stateless in-and-out, like ``pyrefly check``: spawn a fresh interpreter, run
the target under ``sys.monitoring``, collect ``(caller, call-site, callee)``
edges, write ``CALLS_RUNTIME`` relationships into the graph.

    python -m cerberus_bench.reflex.trace --root bench --write
    python -m cerberus_bench.reflex.trace --root bench -- pytest tests/test_x.py -x -q

What this sees that SCIP cannot: dynamic dispatch (``registry[key](x)``,
``getattr`` chains, decorator-resolved calls) — the runtime truth. What it
cannot see: unexecuted code. Edges carry ``hits`` and ``source`` so runtime
confirmation and static-vs-runtime disagreement stay queryable.

Line-number caveat: ``code.co_firstlineno`` points at the first decorator
line for decorated functions, while SCIP/nodes key defs on the ``def`` line.
Endpoint matching therefore falls back to a name-checked ±15-line window —
exact line wins, nearest named candidate otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .paths import REPO

#: How far a decorator block may push ``co_firstlineno`` above the ``def`` line.
LINE_TOLERANCE = 15


def _driver():
    return GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )


def _endpoint_match(
    var: str,
    path_param: str,
    line_param: str,
    name_param: str,
    keep: tuple[str, ...] = (),
) -> str:
    """MATCH fragment resolving a node by exact line, else nearest named match.

    ``keep`` names endpoint variables bound by earlier fragments that must
    survive this fragment's ``WITH`` — without it the second match projects
    ``a`` away and the final ``MERGE`` fails on an unbound variable.
    """
    carry = ", ".join((var, *keep))
    return f"""
        MATCH ({var}:Function {{path: ${path_param}}})
        WHERE {var}.line_number = ${line_param}
           OR ({var}.name = ${name_param}
               AND abs({var}.line_number - ${line_param}) <= {LINE_TOLERANCE})
        WITH {carry} ORDER BY abs({var}.line_number - ${line_param}) LIMIT 1
    """


def _write_edges(
    rows: list[dict[str, Any]], run_id: str, root_prefix: str
) -> tuple[int, int]:
    """MERGE CALLS_RUNTIME edges; returns (written, unmatched)."""
    driver = _driver()
    written = unmatched = 0
    stamped = datetime.now(UTC).isoformat()

    # pyrefly: ignore[implicit-any-parameter]
    def work(tx) -> None:
        nonlocal written, unmatched
        # A trace run is authoritative for the paths it covers: clear this
        # root's prior runtime edges so call sites that moved or vanished
        # cannot leave stale observations behind. Other roots keep theirs.
        # Delete and rewrite share one transaction — a failed MERGE must not
        # leave the root with its old observations already gone.
        tx.run(
            """
            MATCH (a:Function)-[r:CALLS_RUNTIME]->()
            WHERE a.path STARTS WITH $root
            DELETE r
            """,
            root=root_prefix,
        ).consume()
        for row in rows:
            res = tx.run(
                _endpoint_match("a", "cp", "cl", "cname_in")
                + _endpoint_match("b", "tp", "tl", "tname", keep=("a",))
                + """
                MERGE (a)-[r:CALLS_RUNTIME {
                    line_number: $line, call_col: $col,
                    callee_name: $tname}]->(b)
                SET r.hits = $hits, r.source = 'sys.monitoring',
                    r.run_id = $run, r.traced_at = $ts,
                    r.observations = coalesce(r.observations, 0) + 1
                RETURN count(r) AS n
                """,
                cp=row["caller_path"],
                cl=row["caller_line"],
                cname_in=row.get("caller_name"),
                tp=row["callee_path"],
                tl=row["callee_line"],
                tname=row["callee_name"],
                line=row["call_line"],
                col=row["call_col"],
                hits=row["hits"],
                run=run_id,
                ts=stamped,
            )
            # pyrefly: ignore[unsupported-operation]
            if res.single()["n"]:
                written += 1
            else:
                unmatched += 1

    with driver.session() as session:
        session.execute_write(work)
    driver.close()
    return written, unmatched


def capture(root: Path, cmd: list[str]) -> tuple[list[dict[str, Any]], int]:
    """Run the isolated tracer and return its observations and workload exit."""
    with tempfile.TemporaryDirectory() as temporary:
        out = Path(temporary) / "trace.json"
        return _capture_to(root, cmd, out)


def _capture_to(root: Path, cmd: list[str], out: Path) -> tuple[list[dict[str, Any]], int]:
    tracer = [
        sys.executable,
        "-m",
        "cerberus_bench.reflex._tracer",
        "--root",
        str(root),
        "--out",
        str(out),
        "--",
        *cmd,
    ]
    print(f"=== trace {' '.join(cmd)}", flush=True)
    result = subprocess.run(tracer, cwd=root, check=False, timeout=600)
    # Nonzero exit is normal: pytest returns the failure count, and failed
    # tests still produce valid call edges. Only a missing file is fatal.
    if not out.is_file():
        raise SystemExit(f"tracer failed with exit {result.returncode}")

    return json.loads(out.read_text(encoding="utf-8")), result.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default="bench")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    args = ap.parse_args()
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    root = (REPO / args.root).resolve()
    rows, status = capture(root, cmd or ["pytest", "tests", "-x", "-q"])
    print(f"raw edges: {len(rows)}")
    if status:
        print(f"trace workload failed with exit status {status}")
        return status

    if args.write:
        run_id = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"
        written, unmatched = _write_edges(rows, run_id, root.as_posix() + "/")
        print(
            f"CALLS_RUNTIME written: {written}  unmatched nodes: {unmatched}"
            f"  run_id: {run_id}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
