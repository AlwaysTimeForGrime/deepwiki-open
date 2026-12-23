"""Regenerate the pyrefly SCIP index and decode it into the domain model.

This module is a thin compatibility facade over ``adapters.scip``. The
protobuf wire format is decoded in the adapter; every caller receives a
``model.scip.index.ScipIndex``.

    python -m cerberus_bench.reflex.scipgen --root bench --out /tmp/bench.scip
"""

from __future__ import annotations

import argparse
from pathlib import Path

from .adapters.scip.decode import PyreflyScipDecoder
from .adapters.scip.pyrefly_index import PyreflyScipGenerator, pyrefly_binary
from .model.scip.index import ScipIndex
from .paths import REPO


def validate_index(
    out: Path,
    root: Path,
    exit_code: int | None = None,
) -> ScipIndex:
    """Decode and validate a SCIP file against the expected project root."""
    return PyreflyScipDecoder().decode_with_context(
        Path(out), expected_root=Path(root), exit_code=exit_code
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default="bench", help="project directory")
    ap.add_argument("--out", type=Path, required=True, help="SCIP output path")
    args = ap.parse_args(argv)

    root = Path(args.root)
    if not root.is_absolute():
        root = REPO / root
    root = root.resolve()
    args.out.parent.mkdir(parents=True, exist_ok=True)

    print(f"=== scipgen {pyrefly_binary()} check --report-scip {args.out}", flush=True)
    generator = PyreflyScipGenerator(out=args.out)
    index = generator.generate(root)
    print(
        f"index written: {args.out} ({args.out.stat().st_size} bytes, "
        f"{len(index.documents)} documents)"
    )
    return 0


__all__ = ["main", "pyrefly_binary", "validate_index"]


if __name__ == "__main__":
    raise SystemExit(main())
