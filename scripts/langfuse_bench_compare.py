#!/usr/bin/env python
"""Compare two canonical benchmark runs in Langfuse."""
from __future__ import annotations

from deepwiki_bench.langfuse_export import compare_main

if __name__ == "__main__":
    raise SystemExit(compare_main())
