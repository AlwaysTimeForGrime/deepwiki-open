"""Tests for the markdown-aware claim splitter."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import markdown_claims

try:
    markdown_claims.load_parser()
    HAS_GRAMMAR = True
except Exception:  # pragma: no cover - environment-specific
    HAS_GRAMMAR = False

pytestmark = pytest.mark.skipif(not HAS_GRAMMAR, reason="markdown grammar unavailable")

SAMPLE = """# Where the pipeline lives

The benchmark pipeline is in pipeline.py. It runs retrieve, rerank, purity, and generate.

## Details

- The stage order is fixed.
- Gates are validated before preflight.

```python
print("not a claim")
```

> Quoted claims count too.

| a | b |
|---|---|
| 1 | 2 |
"""


def test_claims_split_blocks_and_skip_code_and_tables() -> None:
    claims = markdown_claims.extract_claims(SAMPLE, "answer.md")

    assert [claim["block"] for claim in claims] == [
        "paragraph",
        "paragraph",
        "list_item",
        "list_item",
        "paragraph",
    ]
    assert claims[0]["section"] == "Where the pipeline lives"
    assert claims[2]["section"] == "Details"
    assert all("not a claim" not in claim["claim"] for claim in claims)
    assert all("|" not in claim["claim"] for claim in claims)


def test_headings_are_not_claims() -> None:
    claims = markdown_claims.extract_claims("# Title\n\nA short claim.")

    assert len(claims) == 1
    assert claims[0]["claim"] == "A short claim."
    assert claims[0]["section"] == "Title"
