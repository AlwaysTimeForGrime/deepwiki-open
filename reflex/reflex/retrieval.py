"""Forward ``python -m reflex.retrieval`` to the retrieval CLI."""

from __future__ import annotations

from .cli.retrieve import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
