#!/usr/bin/env python
"""Compare benchmark variants using repeated canonical runs per variant."""
from __future__ import annotations

from deepwiki_bench.langfuse_export import replicate_comparison_main

if __name__ == "__main__":
    raise SystemExit(replicate_comparison_main())
