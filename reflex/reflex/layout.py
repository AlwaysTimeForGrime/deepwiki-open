"""Run the snapshot layout enrichment from the Reflex module CLI."""

from .cli.layout import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
