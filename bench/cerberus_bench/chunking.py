"""Source chunkers with exact source spans.

The cAST implementation is ported from ``api.rag.structural_splitter`` and
deliberately has no adalflow dependency. The word chunker is line-aware so
every chunk carries a real source span; the legacy toy chunker is retained for
compatibility with older callers and tests.
"""

from __future__ import annotations

import ast
import bisect
import io
import re
import string
import tokenize
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import numpy as np

from .models import Chunk, SourceFile


class Chunker(Protocol):
    name: str

    def chunk(self, source: SourceFile) -> list[Chunk]: ...


class FixedWindowChunker:
    name = "fixed-window"

    def __init__(self, *, lines_per_chunk: int) -> None:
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
    """Retired: preserved only so old import paths fail loudly in review.

    It reported every chunk's span as the whole file, which corrupts any
    span-based metric. Use :class:`LineWordChunker`.
    """

    name = "word"

    def __init__(self, *, words_per_chunk: int):
        raise NotImplementedError(
            "WordChunker is retired; use LineWordChunker, which preserves source spans"
        )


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
    # Python is parsed by `ast` (see _python_ast_root) but the tree-sitter
    # grammar stays listed so the fallback path reports the same symbols.
    "python": {
        "function_definition",
        "class_definition",
        "FunctionDef",
        "AsyncFunctionDef",
        "ClassDef",
    },
}

# Fields that hold statement lists, i.e. the children the splitter may cut
# between. Everything else (expressions, arguments, contexts) stays inside
# its statement.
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


def _non_whitespace_prefix(src: bytes) -> np.ndarray:
    """Prefix sums of non-whitespace code points over a UTF-8 byte string.

    Indexed by byte offset, so a node's size is ``prefix[end] - prefix[start]``.
    UTF-8 continuation bytes (10xxxxxx) are not counted, so each code point
    costs one — matching the paper's "non-whitespace characters" rather than
    counting bytes.
    """
    raw = np.frombuffer(src, dtype=np.uint8)
    whitespace = np.zeros(256, dtype=bool)
    for ch in string.whitespace:
        whitespace[ord(ch)] = True
    is_codepoint_start = (raw & 0xC0) != 0x80
    counted = is_codepoint_start & ~whitespace[raw]
    return np.concatenate((np.zeros(1, dtype=np.int32), np.cumsum(counted, dtype=np.int32)))


# pyrefly: ignore[implicit-any-parameter]
def _first_line(node) -> str:
    text = node.text.decode("utf8", "replace") if node.text else ""
    return text.split("\n", 1)[0].strip()


# pyrefly: ignore[implicit-any-parameter]
def _node_lines(node) -> tuple[int, int]:
    if hasattr(node, "start_line"):
        return node.start_line, node.end_line
    start = node.start_point.row + 1
    row, column = node.end_point
    end = row if column == 0 and row > node.start_point.row else row + 1
    return start, end


class _AstNode:
    """A CPython `ast` node wearing the tree-sitter surface the splitter uses.

    Only the six attributes the splitter touches are provided, so the cAST
    algorithm stays untouched: type, children, child_count, start_byte,
    end_byte, text.
    """

    __slots__ = ("type", "children", "start_byte", "end_byte", "_src", "_id",
                 "start_line", "end_line")

    def __init__(self, kind: str, start: int, end: int, src: bytes,
                 start_line: int = 1, end_line: int = 1) -> None:
        self.type = kind
        self.start_byte = start
        self.end_byte = end
        self.children: list["_AstNode"] = []
        self._src = src
        self._id = id(self)
        self.start_line = start_line
        self.end_line = end_line

    @property
    def id(self) -> int:
        """Stable key for the splitter's size cache (tree-sitter has one too)."""
        return self._id

    @property
    def child_count(self) -> int:
        return len(self.children)

    @property
    def text(self) -> bytes:
        return self._src[self.start_byte:self.end_byte]


def _walk_ast(node: _AstNode):
    yield node
    for child in node.children:
        yield from _walk_ast(child)


def _python_ast_root(text: str) -> _AstNode:
    """Parse Python with the interpreter's own parser.

    Two things `ast` discards are restored so the splitter sees the tree shape
    tree-sitter would give it, with exact offsets:

    - comments, re-attached as trivia children of the innermost block that
      contains them (the splitter's carry logic then keeps them with code);
    - decorators, because ``FunctionDef.lineno`` points at ``def`` and would
      otherwise strand ``@app.route`` in the previous chunk.
    """
    # pyrefly: ignore[missing-attribute]
    tree = ast.parse(text)
    src = text.encode("utf8")
    lines = text.splitlines(keepends=True)

    line_starts = [0]
    for index, byte in enumerate(src):
        if byte == 0x0A:
            line_starts.append(index + 1)

    def offset(lineno: int, column: int) -> int:
        return line_starts[lineno - 1] + column

    # pyrefly: ignore[missing-attribute]
    def build(node: ast.AST) -> _AstNode:
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.Module):
            last_line = max(len(text.splitlines()), 1)
            built = _AstNode("Module", 0, len(src), src, 1, last_line)
        else:
            start_line = node.lineno
            start = offset(node.lineno, node.col_offset)
            end = offset(node.end_lineno, node.end_col_offset)
            decorators = getattr(node, "decorator_list", None)
            if decorators:
                start_line = min(start_line, decorators[0].lineno)
                start = min(start, line_starts[decorators[0].lineno - 1])
            built = _AstNode(type(node).__name__, start, end, src,
                             start_line, node.end_lineno)
        kind = type(node).__name__
        block_fields = _AST_BLOCK_FIELDS.get(kind)
        if block_fields is None:
            # Only used when this node alone exceeds the budget: expose the
            # expression children so an oversized statement can be split,
            # mirroring tree-sitter's recursion.
            # pyrefly: ignore[missing-attribute]
            for field, value in ast.iter_fields(node):
                if field == "ctx":
                    continue
                values = value if isinstance(value, list) else [value]
                for child in values:
                    # pyrefly: ignore[missing-attribute]
                    if isinstance(child, ast.AST) and getattr(child, "lineno", None) is not None:
                        built.children.append(build(child))
        else:
            for field in block_fields:
                for child in getattr(node, field, None) or ():
                    # pyrefly: ignore[missing-attribute]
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
        target.children.append(_AstNode("line_comment", start, end, src,
                                        start_row, end_row))

    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type != tokenize.COMMENT:
                continue
            (start_row, start_col), (end_row, end_col) = token.start, token.end
            add_comment(
                line_starts[start_row - 1] + len(lines[start_row - 1][:start_col].encode("utf8")),
                line_starts[end_row - 1] + len(lines[end_row - 1][:end_col].encode("utf8")),
                start_row, end_row,
            )
    except (tokenize.TokenError, IndexError):
        pass

    for node in _walk_ast(root):
        node.children.sort(key=lambda child: child.start_byte)

    return root


class CastChunker:
    """cAST structural chunker with a line-aware word fallback."""

    name = "cast"

    def __init__(self, *, budget: int = 800, fallback: Chunker | None = None,
                 python_ast: bool = True) -> None:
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
        """Word chunks, labelled with why structural chunking did not run."""
        return [
            chunk.model_copy(update={"metadata": {**chunk.metadata, "fallback_reason": reason}})
            for chunk in self.fallback.chunk(source)
        ]

    def _root_node(self, text: str, src: bytes, language: str):
        """Prefer CPython's parser for Python; fall back to tree-sitter."""
        if language == "python" and self.python_ast:
            try:
                return _python_ast_root(text)
            except (SyntaxError, ValueError, tokenize.TokenError):
                pass
        # pyrefly: ignore[missing-attribute]
        return _get_parser(language).parse(src).root_node

    def _structural_chunks(self, source: SourceFile, language: str) -> list[Chunk]:
        src = source.text.encode("utf8")
        root = self._root_node(source.text, src, language)
        prefix = _non_whitespace_prefix(src)
        sizes: dict[int, int] = {}

        # pyrefly: ignore[implicit-any-parameter]
        def size(node) -> int:
            cached = sizes.get(node.id)
            if cached is None:
                cached = int(prefix[node.end_byte] - prefix[node.start_byte])
                sizes[node.id] = cached
            return cached

        definition_types = DEFINITION_NODE_TYPES.get(language, set())

        # pyrefly: ignore[implicit-any-parameter]
        def span(first, last) -> int:
            """Non-whitespace count from the start of one node to the end of another.

            Measuring the span, rather than summing node sizes, includes the
            keywords between nodes (`else:`, `except`, `elif`), which CPython's
            AST does not represent as nodes of their own.
            """
            return int(prefix[last.end_byte] - prefix[first.start_byte])

        # pyrefly: ignore[implicit-any-type-argument]
        def carry_into(carry: list, merged: list[tuple[list, tuple]], outer: tuple):
            """Attach trailing trivia to the next window, or give it its own."""
            if not carry:
                return merged
            if merged and span(carry[0], merged[0][0][-1]) <= self.budget:
                merged[0] = (carry + merged[0][0], merged[0][1])
                return merged
            return [(carry, outer)] + merged

        # pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
        def descend(node, ancestors: tuple) -> list[tuple[list, tuple]]:
            """Windows for a node that does not fit on its own."""
            if not node.child_count:
                return [([node], ancestors)]
            return merge(split(node.children, ancestors + (node,)))

        # pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
        def split(nodes, ancestors: tuple):
            # pyrefly: ignore[implicit-any-type-argument]
            windows: list[tuple[list, tuple]] = []
            # pyrefly: ignore[implicit-any-type-argument]
            current: list = []

            # pyrefly: ignore[implicit-any-type-argument]
            def flush() -> list:
                nonlocal current
                # pyrefly: ignore[implicit-any-type-argument]
                carry: list = []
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
                        windows.extend(carry_into(carry, descend(node, ancestors), ancestors))
                        continue
                    current = carry

                current.append(node)

            carry = flush()
            if carry:
                windows.append((carry, ancestors))
            return windows

        # pyrefly: ignore[implicit-any-type-argument]
        def merge(windows: list[tuple[list, tuple]]) -> list[tuple[list, tuple]]:
            """Bottom-up pass: pack consecutive sibling windows into one chunk."""
            # pyrefly: ignore[implicit-any-type-argument]
            merged: list[tuple[list, tuple]] = []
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
            symbols = [_first_line(node) for node in ancestors if node.type in definition_types]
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


def build_chunker(
    strategy: str,
    *,
    budget: int = 800,
    word_budget: int = 350,
    word_overlap: int = 100,
) -> Chunker:
    if strategy == "cast":
        return CastChunker(budget=budget)
    if strategy == "word":
        return LineWordChunker(words_per_chunk=word_budget, overlap=word_overlap)
    raise ValueError(f"unknown chunker: {strategy}")
