#!/usr/bin/env python
"""Summarize repeated canonical benchmark runs in Langfuse."""
from __future__ import annotations

from deepwiki_bench.langfuse_export import stability_main

if __name__ == "__main__":
    raise SystemExit(stability_main())
