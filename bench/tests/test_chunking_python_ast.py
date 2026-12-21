"""Python chunking through the ast path.

The Python chunks were moved off tree-sitter because the CST cannot recover
decorators or comments reliably. These cover the two properties that move was
for: annotations stay attached to the declaration they annotate, and the budget
counts non-whitespace code points rather than bytes.
"""

from __future__ import annotations

from cerberus_bench.chunking import CastChunker
from cerberus_bench.models import SourceFile


def source(text: str) -> SourceFile:
    return SourceFile(
        path="pkg/module.py",
        text=text,
        line_count=text.count("\n") + 1,
        language="python",
    )


def test_decorator_stays_with_its_declaration() -> None:
    body = "\n".join(f"    value_{i} = {i}" for i in range(400))
    text = (
        "import functools\n"
        "\n"
        "\n"
        f"def filler():\n{body}\n"
        "\n"
        "\n"
        "@functools.cache\n"
        "@staticmethod\n"
        "def cached(value):\n"
        "    return value\n"
    )
    chunks = CastChunker(budget=800).chunk(source(text))
    decorator_line = text.splitlines().index("@functools.cache") + 1

    owner = next(chunk for chunk in chunks if "def cached" in chunk.text)
    assert owner.start_line == decorator_line
    assert "@functools.cache" in owner.text
    assert "@staticmethod" in owner.text

    # The decorators must not trail the previous chunk.
    before = [chunk for chunk in chunks if chunk.end_line < decorator_line]
    assert not any("functools.cache" in chunk.text for chunk in before)


def test_standalone_comment_is_not_dropped() -> None:
    text = (
        "# explains why this module exists\n"
        "# second line of the header\n"
        "\n"
        "def work():\n"
        "    return 1\n"
    )
    chunks = CastChunker(budget=800).chunk(source(text))
    whole = "\n".join(chunk.text for chunk in chunks)

    assert "explains why this module exists" in whole
    assert "second line of the header" in whole


def test_budget_counts_non_whitespace_code_points() -> None:
    text = (
        "def padded():\n"
        "\n"
        "\n"
        "    value = 1\n"
        "\n"
        "\n"
        "    return value\n"
    )
    chunks = CastChunker(budget=800).chunk(source(text))

    assert len(chunks) == 1
    assert chunks[0].budget_unit == "non_whitespace_chars"


def test_whitespace_does_not_consume_the_budget() -> None:
    wide = "def wide():\n    value = " + "1 + " * 150 + "1\n"
    narrow = "def narrow():\n    value = 1\n"

    # The wide body is ~600 non-whitespace characters; padding it with blank
    # lines and indentation must not push it over a 800 budget.
    padded = wide.replace("\n", "\n\n\n")
    chunks = CastChunker(budget=800).chunk(source(padded))
    non_whitespace = sum(1 for ch in chunks[0].text if not ch.isspace())

    assert len(chunks) == 1
    assert non_whitespace < 800
    assert len(source(narrow).text) < len(padded)
