"""Source chunkers with exact source spans.

The cAST implementation is ported from ``api.rag.structural_splitter`` and
deliberately has no adalflow dependency. The word chunker is line-aware so
every chunk carries a real source span; the legacy toy chunker is retained for
compatibility with older callers and tests.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Sequence
from itertools import accumulate
from pathlib import Path
from typing import Protocol

from .models import Chunk, SourceFile


class Chunker(Protocol):
    name: str

    def chunk(self, source: SourceFile) -> list[Chunk]: ...


class FixedWindowChunker:
    name = "fixed-window"

    def __init__(self, *, lines_per_chunk: int):
        if lines_per_chunk < 1:
            raise ValueError("lines_per_chunk must be positive")
        self.lines_per_chunk = lines_per_chunk

    def chunk(self, source: SourceFile) -> list[Chunk]:
        lines = source.text.splitlines()
        chunks: list[Chunk] = []
        for index in range(0, len(lines), self.lines_per_chunk):
            window = lines[index : index + self.lines_per_chunk]
            chunks.append(
                Chunk(
                    text="\n".join(window),
                    file=source.path,
                    start_line=index + 1,
                    end_line=min(index + self.lines_per_chunk, len(lines)),
                    variant=self.name,
                    budget=self.lines_per_chunk,
                    budget_unit="lines",
                )
            )
        return chunks


class WordChunker:
    """Legacy whitespace chunker.

    Kept for callers that only need chunk text. It does **not** preserve source
    spans and must not be used by evaluators. Use :class:`LineWordChunker`.
    """

    name = "word"

    def __init__(self, *, words_per_chunk: int):
        if words_per_chunk < 1:
            raise ValueError("budget must be positive")
        self.words_per_chunk = words_per_chunk

    def chunk(self, source: SourceFile) -> list[Chunk]:
        words = source.text.split()
        return [
            Chunk(
                text=" ".join(words[index : index + self.words_per_chunk]),
                file=source.path,
                start_line=1,
                end_line=source.line_count,
                variant=self.name,
                budget=self.words_per_chunk,
                budget_unit="words",
            )
            for index in range(0, len(words), self.words_per_chunk)
            if words[index : index + self.words_per_chunk]
        ]


class LineWordChunker:
    """Word-window chunker that preserves exact line spans."""

    name = "word"

    def __init__(self, *, words_per_chunk: int = 350, overlap: int = 100):
        if words_per_chunk < 1:
            raise ValueError("word budget must be positive")
        if overlap < 0 or overlap >= words_per_chunk:
            raise ValueError("overlap must be in [0, words_per_chunk)")
        self.words_per_chunk = words_per_chunk
        self.overlap = overlap

    def chunk(self, source: SourceFile) -> list[Chunk]:
        matches = list(re.finditer(r"\S+", source.text))
        if not matches:
            return []

        line_starts = [0] + [index + 1 for index, char in enumerate(source.text) if char == "\n"]
        lines = source.text.splitlines()
        step = max(1, self.words_per_chunk - self.overlap)
        chunks: list[Chunk] = []

        for start in range(0, len(matches), step):
            window = matches[start : start + self.words_per_chunk]
            if not window:
                break
            start_line = bisect.bisect_right(line_starts, window[0].start())
            end_line = bisect.bisect_right(line_starts, window[-1].start())
            text = "\n".join(lines[start_line - 1 : end_line])
            if not text.strip():
                continue
            chunks.append(
                Chunk(
                    text=text,
                    file=source.path,
                    start_line=start_line,
                    end_line=end_line,
                    variant=self.name,
                    budget=self.words_per_chunk,
                    budget_unit="words",
                    metadata={"overlap": self.overlap, "word_start": start, "word_end": start + len(window)},
                )
            )
            if start + self.words_per_chunk >= len(matches):
                break

        return chunks


CODE_EXTENSIONS = {
    ".rs": "rust",
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".java": "java",
    ".rb": "ruby",
    ".cs": "csharp",
}

DEFINITION_NODE_TYPES = {
    "rust": {
        "impl_item",
        "trait_item",
        "mod_item",
        "function_item",
        "struct_item",
        "enum_item",
        "union_item",
    },
    "python": {"function_definition", "class_definition"},
}

TRIVIA_NODE_TYPES = {"line_comment", "block_comment", "attribute_item"}

_PARSERS: dict[str, object] = {}


def _get_parser(language: str):
    if language in _PARSERS:
        return _PARSERS[language]

    from tree_sitter import Parser

    if language == "rust":
        try:
            import tree_sitter_rust
            from tree_sitter import Language

            parser = Parser(Language(tree_sitter_rust.language()))
            _PARSERS[language] = parser
            return parser
        except ImportError:
            pass

    from tree_sitter_language_pack import get_parser

    parser = get_parser(language)
    _PARSERS[language] = parser
    return parser


def _non_whitespace_prefix(src: bytes) -> list[int]:
    return [0] + list(accumulate(1 if not chr(byte).isspace() else 0 for byte in src))


def _first_line(node) -> str:
    text = node.text.decode("utf8", "replace") if node.text else ""
    return text.split("\n", 1)[0].strip()


def _node_lines(node) -> tuple[int, int]:
    start = node.start_point.row + 1
    row, column = node.end_point
    end = row if column == 0 and row > node.start_point.row else row + 1
    return start, end


class CastChunker:
    """cAST structural chunker with a line-aware word fallback."""

    name = "cast"

    def __init__(self, *, budget: int = 1400, fallback: Chunker | None = None):
        if budget < 1:
            raise ValueError("budget must be positive")
        self.budget = budget
        self.fallback = fallback or LineWordChunker()

    def chunk(self, source: SourceFile) -> list[Chunk]:
        language = CODE_EXTENSIONS.get(Path(source.path).suffix.lower())
        if language is None or language != source.language:
            return self.fallback.chunk(source)
        try:
            return self._structural_chunks(source, language)
        except Exception:
            return self.fallback.chunk(source)

    def _structural_chunks(self, source: SourceFile, language: str) -> list[Chunk]:
        parser = _get_parser(language)
        src = source.text.encode("utf8")
        root = parser.parse(src).root_node
        prefix = _non_whitespace_prefix(src)

        def size(node) -> int:
            return prefix[node.end_byte] - prefix[node.start_byte]

        definition_types = DEFINITION_NODE_TYPES.get(language, set())

        def split(nodes, ancestors: tuple):
            windows: list[tuple[list, tuple]] = []
            current: list = []
            current_size = 0

            def flush() -> list:
                nonlocal current, current_size
                carry: list = []
                while current and current[-1].type in TRIVIA_NODE_TYPES:
                    carry.insert(0, current.pop())
                if current:
                    windows.append((current, ancestors))
                current = []
                current_size = 0
                return carry

            for node in nodes:
                node_size = size(node)
                if node_size > self.budget:
                    carry = flush()
                    if node.child_count:
                        children = split(node.children, ancestors + (node,))
                        merged = merge(children)
                        if carry and merged:
                            merged[0] = (carry + merged[0][0], merged[0][1])
                        windows.extend(merged)
                    else:
                        windows.append((carry + [node], ancestors))
                    continue

                if current and current_size + node_size > self.budget:
                    current = flush()
                    current_size = sum(size(item) for item in current)

                current.append(node)
                current_size += node_size

            carry = flush()
            if carry:
                windows.append((carry, ancestors))
            return windows

        def merge(windows: list[tuple[list, tuple]]) -> list[tuple[list, tuple]]:
            merged: list[tuple[list, tuple]] = []
            for nodes, ancestors in windows:
                if merged:
                    combined = merged[-1][0] + nodes
                    if sum(size(item) for item in combined) <= self.budget:
                        merged[-1] = (combined, merged[-1][1])
                        continue
                merged.append((list(nodes), ancestors))
            return merged

        if size(root) <= self.budget:
            windows = [([root], ())]
        else:
            windows = split(root.children, ())

        chunks: list[Chunk] = []
        for nodes, ancestors in windows:
            if not nodes:
                continue
            first, last = nodes[0], nodes[-1]
            start_line, _ = _node_lines(first)
            _, end_line = _node_lines(last)
            text = src[first.start_byte : last.end_byte].decode("utf8", "replace")
            if not text.strip():
                continue
            symbols = [_first_line(node) for node in ancestors if node.type in definition_types]
            chunks.append(
                Chunk(
                    text=text,
                    file=source.path,
                    start_line=start_line,
                    end_line=end_line,
                    variant=self.name,
                    budget=self.budget,
                    budget_unit="chars",
                    metadata={
                        "node_count": len(nodes),
                        "symbols": symbols,
                    },
                )
            )
        return chunks


def build_chunker(
    strategy: str,
    *,
    budget: int = 1400,
    word_budget: int = 350,
    word_overlap: int = 100,
) -> Chunker:
    if strategy == "cast":
        return CastChunker(budget=budget)
    if strategy == "word":
        return LineWordChunker(words_per_chunk=word_budget, overlap=word_overlap)
    raise ValueError(f"unknown chunker: {strategy}")
