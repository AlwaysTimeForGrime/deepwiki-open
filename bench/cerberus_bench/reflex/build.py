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

    python -m cerberus_bench.reflex.build --root bench --scip bench.scip --write

Each step is also runnable on its own with the same flags; this just sequences
them and stops at the first failure.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from .paths import PACKAGE

STEPS = [
    ("nodes", ["--root", "{root}", "--scip", "{scip}"]),
    ("spans", ["--root", "{root}"]),
    ("calls", ["--scip", "{scip}", "--root", "{root}"]),
    ("imports", ["--root", "{root}"]),
    ("enrich", ["--root", "{root}", "--scip", "{scip}"]),
    ("external", ["--root", "{root}"]),
    ("chunks", ["--root", "{root}", "--budget", "{budget}"]),
    ("params", ["--root", "{root}"]),
    ("structure", ["--root", "{root}", "--scip", "{scip}"]),
    ("context", ["--root", "{root}"]),
    # pyrefly: ignore[implicit-any-empty-container]
    ("embed", []),
    # Deterministic edge checks last: a build that cannot verify its own edges
    # is not done (round 9 ran it as a manual post-step; it belongs here).
    # pyrefly: ignore[implicit-any-empty-container]
    ("verify", []),
]


def run_module(name: str, argv: list[str]) -> None:
    cmd = [sys.executable, "-m", f"cerberus_bench.reflex.{name}", *argv]
    print(f"\n=== {name} {' '.join(argv)}", flush=True)
    result = subprocess.run(cmd, check=False)
    if result.returncode != 0:
        raise SystemExit(f"{name} failed with exit {result.returncode}")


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--scip", required=True)
    ap.add_argument("--budget", type=int, default=800)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--skip", default="", help="comma-separated step names to skip")
    ap.add_argument(
        "--gds", action="store_true", help="run gds.cypher after the writers"
    )
    args = ap.parse_args()

    skip = {s.strip() for s in args.skip.split(",") if s.strip()}
    write = ["--write"] if args.write else []
    for name, template in STEPS:
        if name in skip:
            print(f"\n=== {name} skipped")
            continue
        argv = [
            t.format(root=args.root, scip=args.scip, budget=args.budget)
            for t in template
        ]
        run_module(name, [*argv, *write])

    if args.gds:
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(
            os.environ["NEO4J_URI"],
            auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
        )
        print("\n=== gds", flush=True)
        run_gds(driver)
        driver.close()

    print("\ndone")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
