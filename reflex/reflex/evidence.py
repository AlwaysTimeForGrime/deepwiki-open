"""Forward ``python -m reflex.evidence`` to the evidence CLI."""

from __future__ import annotations

from .cli.capture import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
