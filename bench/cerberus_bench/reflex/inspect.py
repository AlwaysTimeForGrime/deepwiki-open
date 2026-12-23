"""Forward ``python -m cerberus_bench.reflex.inspect`` to the snapshot CLI."""

from __future__ import annotations

from .cli.inspect import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
