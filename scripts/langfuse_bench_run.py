#!/usr/bin/env python
"""CLI entry point for exporting benchmark run metrics to Langfuse."""
from __future__ import annotations

from deepwiki_bench.langfuse_export import main

if __name__ == "__main__":
    raise SystemExit(main())
