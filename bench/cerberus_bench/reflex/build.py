"""Compatibility CLI forwarder for local snapshot rebuilds."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from .cli.build import main as _cli_main
from .helpers.paths import REPO

if TYPE_CHECKING:
    from .ports.graph.store import GraphStore
    from .ports.scip.ingestion import ScipDecoder, ScipGenerator


def main(
    argv: list[str] | None = None,
    *,
    generator: ScipGenerator | None = None,
    decoder: ScipDecoder | None = None,
    graph_store: GraphStore | None = None,
) -> int:
    """Forward ``cerberus_bench.reflex.build`` invocations to ``cli.build``."""
    raw = list(argv) if argv is not None else sys.argv[1:]
    if any(flag in raw for flag in ("-h", "--help")):
        return _cli_main(
            raw, generator=generator, decoder=decoder, graph_store=graph_store
        )
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--root")
    parser.add_argument("--write", action="store_true")
    known, rest = parser.parse_known_args(raw)
    forwarded: list[str] = []
    if known.root is not None:
        root_path = Path(known.root)
        if not root_path.is_absolute():
            root_path = REPO / root_path
        forwarded.extend(("--root", str(root_path)))
    forwarded.extend(rest)
    return _cli_main(
        forwarded, generator=generator, decoder=decoder, graph_store=graph_store
    )


__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
