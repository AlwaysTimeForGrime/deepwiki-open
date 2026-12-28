"""Child composition root for isolated memory probes.

Selects the concrete workspace factory and injects it into the probe body
in ``memory_probe``. The subprocess request carries only the engine name
and probe inputs — never a pickled factory — so factories holding
unpicklable callables work unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        raise SystemExit(
            "usage: python -m cerberus_bench.reflex.cli.memory_probe_child INPUT OUTPUT"
        )
    from ..adapters.evaluation.factory import DefaultWorkspaceFactory
    from ..app.evaluation.memory_probe import run_probe_child

    run_probe_child(DefaultWorkspaceFactory(), Path(args[0]), Path(args[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
