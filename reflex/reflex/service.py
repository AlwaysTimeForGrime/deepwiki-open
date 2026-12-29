"""CLI forwarder for the local Reflex graph query service."""

from .cli.service import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
