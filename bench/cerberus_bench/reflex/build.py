"""Run the graph writers in the only order that is correct.

The order is load-bearing, and getting it wrong fails silently rather than
loudly. Three examples, each measured:

- ``build_graph`` sets ``end_line`` from the SCIP definition range, which covers
  only the symbol name. Run after ``spans``, it collapses every function to one
  line: CHUNK_OF 1,710 -> 1,236, purity 80% -> 54%, DECLARES 323 -> 139.
- ``context`` reads CHUNK_OF. Run before ``chunks`` links them, every chunk gets
  an empty ``defines``/``uses`` and a context of just ``# <path>``.
- ``structure`` matches overrides on ``params``/``arity``, so ``params`` runs
  before it.
- ``cpg`` reads ``f.signature`` for EVAL_TYPE edges, which ``context`` writes,
  so ``cpg`` runs after ``context``.

    python -m cerberus_bench.reflex.build --root bench --write

``--scip`` is optional: by default the build regenerates the index with
``scipgen`` (``pyrefly check --report-scip``) so SCIP-derived edges can never
join against stale line numbers. Pass ``--scip`` only to reproduce a build
against a specific index.

Each step is also runnable on its own with the same flags; this just sequences
them and stops at the first failure.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .paths import PACKAGE, REPO

STEPS = [
    ("nodes", ["--root", "{root}", "--scip", "{scip}"]),
    ("spans", ["--root", "{root}"]),
    ("calls", ["--scip", "{scip}", "--root", "{root}"]),
    ("imports", ["--root", "{root}"]),
    ("enrich", ["--root", "{root}", "--scip", "{scip}"]),
    ("external", ["--root", "{root}"]),
    ("external_scip", ["--scip", "{scip}", "--root", "{root}"]),
    ("stubresolve", ["--scip", "{scip}", "--root", "{root}"]),
    # pyrefly: ignore[implicit-any-empty-container]
    ("runtime_sig", []),
    # references' external branch MATCHes existing External* nodes, so it must
    # run after the external writers; callshape stamps CALLS_EXTERNAL too, so
    # it must run after external_scip as well.
    ("references", ["--scip", "{scip}", "--root", "{root}"]),
    ("callshape", ["--root", "{root}"]),
    ("chunks", ["--root", "{root}", "--budget", "{budget}"]),
    ("params", ["--root", "{root}"]),
    ("structure", ["--root", "{root}", "--scip", "{scip}"]),
    ("context", ["--root", "{root}"]),
    # cpg reads f.signature, which context writes — it must run after it or
    # EVAL_TYPE extraction sees NULL signatures on a fresh build.
    ("cpg", ["--root", "{root}"]),
    # Semantic embedding moved to ``retrieval index`` over published snapshots.
    # pyrefly: ignore[implicit-any-empty-container]
    ("arityaudit", []),
    # Deterministic edge checks last: a build that cannot verify its own edges
    # is not done (round 9 ran it as a manual post-step; it belongs here).
    # pyrefly: ignore[implicit-any-empty-container]
    ("verify", []),
]


def run_module(name: str, argv: list[str]) -> float:
    cmd = [sys.executable, "-m", f"cerberus_bench.reflex.{name}", *argv]
    print(f"\n=== {name} {' '.join(argv)}", flush=True)
    start = time.perf_counter()
    result = subprocess.run(cmd, check=False, timeout=600)
    elapsed = time.perf_counter() - start
    print(f"=== {name} done in {elapsed:.1f}s", flush=True)
    if result.returncode != 0:
        raise SystemExit(f"{name} failed with exit {result.returncode}")
    return elapsed


# pyrefly: ignore[implicit-any-parameter]
def run_gds(driver) -> None:
    """Analytics and similarity, as statements rather than a plugin CLI."""
    script = (PACKAGE / "gds.cypher").read_text(encoding="utf-8")
    statements = [s.strip() for s in script.split(";") if s.strip()]
    with driver.session(database="neo4j") as session:
        for statement in statements:
            if statement.startswith("//"):
                statement = "\n".join(
                    line
                    for line in statement.splitlines()
                    if not line.strip().startswith("//")
                ).strip()
            if not statement:
                continue
            first = " ".join(statement.split())[:70]
            print(f"  gds: {first} ...", flush=True)
            session.run(statement).consume()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument(
        "--scip",
        default=None,
        help="reuse an existing SCIP index; default regenerates one via scipgen",
    )
    ap.add_argument("--budget", type=int, default=800)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--target", type=Path, help="publish a verified base snapshot to a local .rl file")
    ap.add_argument("--parallel", action="store_true", help="overlap the first local stage batch")
    ap.add_argument("--lsp-script", type=Path, help="replay LSP responses for the local rebuild")
    ap.add_argument("--measure", type=Path, help="save local rebuild timings to JSON")
    ap.add_argument("--skip", default="", help="comma-separated step names to skip")
    ap.add_argument(
        "--gds", action="store_true", help="run gds.cypher after the writers"
    )
    ap.add_argument(
        "--audit",
        action="store_true",
        help="run the LLM edge audit after the writers (optional; needs a model key)",
    )
    args = ap.parse_args(argv)

    if args.target is not None:
        if not args.write:
            ap.error("--target publishes a snapshot and requires --write")
        if args.skip or args.gds or args.audit:
            ap.error("--skip, --gds, and --audit apply to the legacy build")
        from .cli.build import main as local_build_main

        local = ["--root", str(REPO / args.root), "--budget", str(args.budget),
                 "--target", str(args.target)]
        for option, value in (("--scip", args.scip), ("--lsp-script", args.lsp_script),
                              ("--measure", args.measure)):
            if value is not None:
                local.extend((option, str(value)))
        if args.parallel:
            local.append("--parallel")
        return local_build_main(local)
    if args.parallel or args.lsp_script or args.measure:
        ap.error("--parallel, --lsp-script, and --measure require a local --target")

    skip = {s.strip() for s in args.skip.split(",") if s.strip()}
    write = ["--write"] if args.write else []

    scip = args.scip
    tmp: tempfile._TemporaryFileWrapper[bytes] | None = None
    timings: list[tuple[str, float]] = []
    if scip is None:
        # Stateless default: the index is derived from source, so derive it.
        # A stale committed index silently drops edges whose join keys point
        # at lines that no longer exist (round: call_col drift on nodes.py).
        tmp = tempfile.NamedTemporaryFile(suffix=".scip", delete=False)
        tmp.close()
        timings.append(("scipgen", run_module(name="scipgen", argv=["--root", args.root, "--out", tmp.name])))
        scip = tmp.name
    else:
        # A supplied index gets the same gate scipgen applies to a generated
        # one: missing, empty, zero-document, or wrong-root input must stop
        # the build before any writer opens a session — nodes.py would
        # otherwise reconcile every live definition as stale.
        from .scipgen import validate_index

        root = Path(args.root)
        if not root.is_absolute():
            root = REPO / root
        validate_index(Path(scip), root.resolve(), None)

    try:
        for name, template in STEPS:
            if name in skip:
                print(f"\n=== {name} skipped")
                continue
            argv = [
                t.format(root=args.root, scip=scip, budget=args.budget)
                for t in template
            ]
            timings.append((name, run_module(name, [*argv, *write])))
    finally:
        if tmp is not None:
            Path(tmp.name).unlink(missing_ok=True)

    # The LLM audit is an optional annotation pass, never part of the
    # deterministic build: it samples edges and stamps verdicts, and a build
    # must be complete and verifiable without it.
    if args.audit:
        timings.append(("audit", run_module("audit", ["--write"])))

    if args.gds:
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(
            os.environ["NEO4J_URI"],
            auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
        )
        print("\n=== gds", flush=True)
        start = time.perf_counter()
        run_gds(driver)
        driver.close()
        timings.append(("gds", time.perf_counter() - start))

    total = sum(t for _, t in timings)
    print("\n=== stage times")
    for name, elapsed in timings:
        print(f"  {name:14s} {elapsed:7.1f}s  {elapsed / total:5.1%}")
    print(f"  {'total':14s} {total:7.1f}s")
    print("\ndone")
    return 0


__all__ = ["STEPS", "main", "run_gds", "run_module"]


if __name__ == "__main__":
    raise SystemExit(main())
