"""Rebuild and publish the static Reflex graph with an invocation-local store."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from . import (
    callshape,
    chunks,
    context,
    cpg,
    external_scip,
    references,
    scipgen,
    structure,
    stubresolve,
    verify,
)
from .evidence import source_fingerprint
from .external import Lsp
from .lsp_script import ScriptedLsp
from .pilot import Ctx, load_index, run_batch, run_sequential
from .publish import normalize_view, publish_view, read_view, write_view
from .relate_session import connect
from .view import GraphView, UpsertNode


def rebuild(
    root: Path,
    index_path: Path,
    lsp_factory: Callable[[], object],
    *,
    budget: int = 800,
    parallel: bool = False,
) -> tuple[GraphView, dict[str, float]]:
    index = load_index(index_path, root)
    seed = GraphView.seed_scip(index, root)
    fingerprint = source_fingerprint(seed)
    ctx = Ctx(root=root, lsp_factory=lsp_factory, scip=index)
    local = ["spans", "calls", "enrich", "imports", "params", "external"]
    run = run_batch if parallel else run_sequential
    view, timings = run(seed, local, ctx)

    # Reuse the relationship derivations that already live in Cypher. The
    # scratch store is fresh for every build and never visible to readers.
    root_args = ["--root", str(root)]
    scip_args = ["--scip", str(index_path)]
    stages = (
        (external_scip, root_args + scip_args),
        (stubresolve, root_args + scip_args),
        (references, root_args + scip_args),
        (callshape, root_args),
        (chunks, root_args + ["--budget", str(budget)]),
        (structure, root_args + scip_args),
        (context, root_args),
        (cpg, root_args),
        (verify, root_args),
    )
    with connect(":memory:") as driver:
        write_view(view, driver)
        for stage, args in stages:
            started = time.perf_counter()
            status = stage.main([*args, "--write"], graph_driver=driver)
            name = stage.__name__.rsplit(".", 1)[-1]
            timings[name] = time.perf_counter() - started
            if status:
                raise ValueError(f"{name} failed with status {status}")
        result = read_view(driver)
    if source_fingerprint(result) != fingerprint:
        raise ValueError("indexed sources changed during the build")
    return result, timings


def stamp_revision(view: GraphView, root: Path) -> tuple[GraphView, str]:
    fingerprint = source_fingerprint(view)
    payload = json.dumps(
        (fingerprint, normalize_view(view)), ensure_ascii=False, separators=(",", ":")
    )
    revision = hashlib.sha256(payload.encode()).hexdigest()
    key = ("ReflexRevision", revision)
    return view.apply(
        UpsertNode(
            key,
            frozenset({"ReflexRevision"}),
            {
                "revision": revision,
                "root": root.as_posix(),
                "source_fingerprint": fingerprint,
                "runtime_status": "pending",
            },
        )
    ), revision


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--scip", type=Path)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--lsp-script", type=Path)
    parser.add_argument("--parallel", action="store_true")
    parser.add_argument("--budget", type=int, default=800)
    parser.add_argument("--measure", type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    start = time.perf_counter()
    with TemporaryDirectory() as temporary:
        index_path = args.scip
        if index_path is None:
            index_path = Path(temporary) / "index.scip"
            if scipgen.main(["--root", str(root), "--out", str(index_path)]):
                return 1

        def lsp_factory():
            if args.lsp_script:
                return ScriptedLsp(args.lsp_script)
            lsp = Lsp(root)
            try:
                lsp.request(
                    "initialize",
                    {
                        "processId": os.getpid(),
                        "rootUri": root.as_uri(),
                        "capabilities": {
                            "textDocument": {
                                "callHierarchy": {"dynamicRegistration": False}
                            }
                        },
                        "workspaceFolders": [{"uri": root.as_uri(), "name": root.name}],
                    },
                )
                lsp.notify("initialized", {})
            except Exception:
                lsp.close()
                raise
            return lsp

        view, timings = rebuild(
            root, index_path, lsp_factory, budget=args.budget, parallel=args.parallel
        )
    view, revision = stamp_revision(view, root)
    publish_start = time.perf_counter()
    publish_view(view, args.target)
    timings["publish"] = time.perf_counter() - publish_start
    report = {
        "revision": revision,
        "base_queryable_seconds": time.perf_counter() - start,
        "stages": timings,
    }
    if args.measure:
        args.measure.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
