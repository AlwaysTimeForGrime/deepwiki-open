"""Structural AST/cAST chunking helpers for DeriveChunks (provider-free)."""

from __future__ import annotations

import ast
import bisect
import io
import re
import string
import tokenize
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class SourceFile:
    """In-memory source unit passed into chunkers."""

    path: str
    text: str
    line_count: int
    language: str
    repository: str | None = None
    revision: str | None = None


@dataclass(frozen=True)
class Chunk:
    """Chunk produced by structural or word-window splitting."""

    text: str
    file: str
    start_line: int
    end_line: int
    variant: str
    budget: int | None = None
    budget_unit: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class Chunker(Protocol):
    name: str

    def chunk(self, source: SourceFile) -> list[Chunk]: ...


class LineWordChunker:
    """Word-window chunker that preserves exact line spans."""

    name = "word"

    def __init__(self, *, words_per_chunk: int = 350, overlap: int = 100) -> None:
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

        line_starts = [0] + [
            index + 1 for index, char in enumerate(source.text) if char == "\n"
        ]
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
                    metadata={
                        "overlap": self.overlap,
                        "word_start": start,
                        "word_end": start + len(window),
                    },
                )
            )
            if start + self.words_per_chunk >= len(matches):
                break

        return chunks


CODE_EXTENSIONS = {
    ".py": "python",
}

DEFINITION_NODE_TYPES = {
    "python": {
        "function_definition",
        "class_definition",
        "FunctionDef",
        "AsyncFunctionDef",
        "ClassDef",
    },
}

_AST_BLOCK_FIELDS = {
    "Module": ("body",),
    "FunctionDef": ("body",),
    "AsyncFunctionDef": ("body",),
    "ClassDef": ("body",),
    "If": ("body", "orelse"),
    "For": ("body", "orelse"),
    "AsyncFor": ("body", "orelse"),
    "While": ("body", "orelse"),
    "With": ("body",),
    "AsyncWith": ("body",),
    "Try": ("body", "handlers", "orelse", "finalbody"),
    "TryStar": ("body", "handlers", "orelse", "finalbody"),
    "ExceptHandler": ("body",),
}

TRIVIA_NODE_TYPES = {"line_comment", "block_comment", "attribute_item"}
_WHITESPACE_BYTES = frozenset(ch.encode("ascii")[0] for ch in string.whitespace)
_PARSERS: dict[str, Any] = {}


def _get_parser(language: str) -> Any:
    if language in _PARSERS:
        return _PARSERS[language]
    if language == "python":
        import tree_sitter_python
        from tree_sitter import Language, Parser

        parser = Parser(Language(tree_sitter_python.language()))
        _PARSERS[language] = parser
        return parser
    raise LookupError(f"unsupported language for tree-sitter fallback: {language}")


def _non_whitespace_prefix(src: bytes) -> list[int]:
    prefix = [0]
    total = 0
    for byte in src:
        if (byte & 0xC0) != 0x80 and byte not in _WHITESPACE_BYTES:
            total += 1
        prefix.append(total)
    return prefix


class _AstNode:
    """CPython ``ast`` node wrapped with the minimal tree-sitter splitter surface."""

    __slots__ = (
        "_id",
        "_src",
        "children",
        "end_byte",
        "end_line",
        "start_byte",
        "start_line",
        "type",
    )

    def __init__(
        self,
        kind: str,
        start: int,
        end: int,
        src: bytes,
        start_line: int = 1,
        end_line: int = 1,
    ) -> None:
        self.type = kind
        self.start_byte = start
        self.end_byte = end
        self.children: list[_AstNode] = []
        self._src = src
        self._id = id(self)
        self.start_line = start_line
        self.end_line = end_line

    @property
    def id(self) -> int:
        return self._id

    @property
    def child_count(self) -> int:
        return len(self.children)

    @property
    def text(self) -> bytes:
        return self._src[self.start_byte : self.end_byte]


def _walk_ast(node: _AstNode):
    yield node
    for child in node.children:
        yield from _walk_ast(child)


def _python_ast_root(text: str) -> _AstNode:
    tree = ast.parse(text)
    src = text.encode("utf8")
    lines = text.splitlines(keepends=True)

    line_starts = [0]
    for index, byte in enumerate(src):
        if byte == 0x0A:
            line_starts.append(index + 1)

    def offset(lineno: int, column: int) -> int:
        return line_starts[lineno - 1] + column

    def build(node: ast.AST) -> _AstNode:
        if isinstance(node, ast.Module):
            last_line = max(len(text.splitlines()), 1)
            built = _AstNode("Module", 0, len(src), src, 1, last_line)
        else:
            lineno = getattr(node, "lineno", None)
            col_offset = getattr(node, "col_offset", None)
            end_lineno = getattr(node, "end_lineno", None)
            end_col_offset = getattr(node, "end_col_offset", None)
            assert (
                isinstance(lineno, int)
                and isinstance(col_offset, int)
                and isinstance(end_lineno, int)
                and isinstance(end_col_offset, int)
            )
            start_line = lineno
            start = offset(lineno, col_offset)
            end = offset(end_lineno, end_col_offset)
            decorators = getattr(node, "decorator_list", None)
            if isinstance(decorators, list) and decorators:
                first_dec_lineno = getattr(decorators[0], "lineno", None)
                if isinstance(first_dec_lineno, int):
                    start_line = min(start_line, first_dec_lineno)
                    start = min(start, line_starts[first_dec_lineno - 1])
            built = _AstNode(
                type(node).__name__, start, end, src, start_line, end_lineno
            )
        kind = type(node).__name__
        block_fields = _AST_BLOCK_FIELDS.get(kind)
        if block_fields is None:
            for field_name, value in ast.iter_fields(node):
                if field_name == "ctx":
                    continue
                values = value if isinstance(value, list) else [value]
                for child in values:
                    if isinstance(child, ast.AST) and getattr(child, "lineno", None) is not None:
                        built.children.append(build(child))
        else:
            for field_name in block_fields:
                for child in getattr(node, field_name, None) or ():
                    if isinstance(child, ast.AST):
                        built.children.append(build(child))
        return built

    root = build(tree)

    def add_comment(start: int, end: int, start_row: int, end_row: int) -> None:
        target, smallest = root, root.end_byte - root.start_byte
        for candidate in _walk_ast(root):
            span = candidate.end_byte - candidate.start_byte
            if candidate.start_byte <= start and end <= candidate.end_byte and span <= smallest:
                target, smallest = candidate, span
        target.children.append(
            _AstNode("line_comment", start, end, src, start_row, end_row)
        )

    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type != tokenize.COMMENT:
                continue
            (start_row, start_col), (end_row, end_col) = token.start, token.end
            add_comment(
                line_starts[start_row - 1]
                + len(lines[start_row - 1][:start_col].encode("utf8")),
                line_starts[end_row - 1]
                + len(lines[end_row - 1][:end_col].encode("utf8")),
                start_row,
                end_row,
            )
    except (tokenize.TokenError, IndexError):
        pass

    for node in _walk_ast(root):
        node.children.sort(key=lambda child: child.start_byte)

    return root


type _TreeNode = Any
type _Ancestors = tuple[_TreeNode, ...]
type _Window = tuple[list[_TreeNode], _Ancestors]


def _first_line(node: _TreeNode) -> str:
    text = node.text.decode("utf8", "replace") if node.text else ""
    return text.split("\n", 1)[0].strip()


def _node_lines(node: _TreeNode) -> tuple[int, int]:
    if isinstance(node, _AstNode):
        return node.start_line, node.end_line
    start = node.start_point.row + 1
    row, column = node.end_point
    end = row if column == 0 and row > node.start_point.row else row + 1
    return start, end


class CastChunker:
    """cAST structural chunker with a line-aware word fallback."""

    name = "cast"

    def __init__(
        self,
        *,
        budget: int = 800,
        fallback: Chunker | None = None,
        python_ast: bool = True,
    ) -> None:
        if budget < 1:
            raise ValueError("budget must be positive")
        self.budget = budget
        self.fallback = fallback or LineWordChunker()
        self.python_ast = python_ast

    def chunk(self, source: SourceFile) -> list[Chunk]:
        language = CODE_EXTENSIONS.get(Path(source.path).suffix.lower())
        if language is None or language != source.language:
            return self._fallback_chunks(source, "unsupported_language")
        try:
            return self._structural_chunks(source, language)
        except Exception as exc:  # pragma: no cover - defensive
            return self._fallback_chunks(source, type(exc).__name__)

    def _fallback_chunks(self, source: SourceFile, reason: str) -> list[Chunk]:
        return [
            replace(chunk, metadata={**chunk.metadata, "fallback_reason": reason})
            for chunk in self.fallback.chunk(source)
        ]

    def _root_node(self, text: str, src: bytes, language: str) -> _TreeNode:
        if language == "python" and self.python_ast:
            try:
                return _python_ast_root(text)
            except (SyntaxError, ValueError, tokenize.TokenError):
                pass
        return _get_parser(language).parse(src).root_node

    def _structural_chunks(self, source: SourceFile, language: str) -> list[Chunk]:
        src = source.text.encode("utf8")
        root = self._root_node(source.text, src, language)
        prefix = _non_whitespace_prefix(src)
        sizes: dict[int, int] = {}

        def size(node: _TreeNode) -> int:
            cached = sizes.get(node.id)
            if cached is None:
                cached = prefix[node.end_byte] - prefix[node.start_byte]
                sizes[node.id] = cached
            return cached

        definition_types = DEFINITION_NODE_TYPES.get(language, set())

        def span(first: _TreeNode, last: _TreeNode) -> int:
            return prefix[last.end_byte] - prefix[first.start_byte]

        def carry_into(
            carry: list[_TreeNode], merged: list[_Window], outer: _Ancestors
        ) -> list[_Window]:
            if not carry:
                return merged
            if merged and span(carry[0], merged[0][0][-1]) <= self.budget:
                merged[0] = (carry + merged[0][0], merged[0][1])
                return merged
            return [(carry, outer)] + merged

        def descend(node: _TreeNode, ancestors: _Ancestors) -> list[_Window]:
            if not node.child_count:
                return [([node], ancestors)]
            return merge(split(node.children, ancestors + (node,)))

        def split(nodes: Sequence[_TreeNode], ancestors: _Ancestors) -> list[_Window]:
            windows: list[_Window] = []
            current: list[_TreeNode] = []

            def flush() -> list[_TreeNode]:
                nonlocal current
                carry: list[_TreeNode] = []
                while current and current[-1].type in TRIVIA_NODE_TYPES:
                    carry.insert(0, current.pop())
                if current:
                    windows.append((current, ancestors))
                current = []
                return carry

            for node in nodes:
                if span(node, node) > self.budget:
                    windows.extend(carry_into(flush(), descend(node, ancestors), ancestors))
                    continue

                if current and span(current[0], node) > self.budget:
                    carry = flush()
                    if carry and span(carry[0], node) > self.budget:
                        windows.extend(
                            carry_into(carry, descend(node, ancestors), ancestors)
                        )
                        continue
                    current = carry

                current.append(node)

            carry = flush()
            if carry:
                windows.append((carry, ancestors))
            return windows

        def merge(windows: list[_Window]) -> list[_Window]:
            merged: list[_Window] = []
            for nodes, ancestors in windows:
                if merged and span(merged[-1][0][0], nodes[-1]) <= self.budget:
                    merged[-1] = (merged[-1][0] + list(nodes), merged[-1][1])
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
            symbols = [
                _first_line(node) for node in ancestors if node.type in definition_types
            ]
            chunks.append(
                Chunk(
                    text=text,
                    file=source.path,
                    start_line=start_line,
                    end_line=end_line,
                    variant=self.name,
                    budget=self.budget,
                    budget_unit="non_whitespace_chars",
                    metadata={
                        "node_count": len(nodes),
                        "symbols": symbols,
                    },
                )
            )
        return chunks


__all__ = ["CastChunker", "Chunk", "LineWordChunker", "SourceFile"]
