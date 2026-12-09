"""Structure-aware code splitting via tree-sitter.

Implements the cAST algorithm from "cAST: Enhancing Code Retrieval-Augmented
Generation with Structural Chunking via Abstract Syntax Tree"
(arXiv:2506.15655): parse the file, greedily merge sibling syntax nodes into a
chunk, and recurse into any node that does not fit the size budget. There is no
per-language allowlist of "interesting" node types -- that is what keeps the
algorithm language-agnostic and what makes comments and attributes survive as
ordinary nodes.

Sizes are counted in non-whitespace characters, as in the paper, so chunks are
comparable across files and languages where tokenizers differ.

Chunk text is sliced from the original bytes, never rebuilt from node texts:
tree-sitter reports byte offsets, so slicing a decoded ``str`` corrupts the
result as soon as the file contains non-ASCII characters.
"""

from __future__ import annotations

from itertools import accumulate
from pathlib import Path
from typing import Optional

from adalflow.components.data_process.text_splitter import TextSplitter
from adalflow.core.types import Document

try:
    from tree_sitter import Parser
except ImportError:  # pragma: no cover - tree-sitter is a hard dependency
    Parser = None  # type: ignore

from api.logger import get_logger

logger = get_logger(__name__)

# Extension -> tree-sitter language name. Only files whose language matches the
# splitter's configured language are parsed; everything else falls back to the
# text splitter, so a Python file is never fed to the Rust grammar.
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

# Node types used only to build the human-readable breadcrumb stored in chunk
# metadata (e.g. "impl ChatComposer > fn handle_key"). They do not affect
# chunk boundaries.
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

_PARSERS: dict[str, "Parser"] = {}


def _get_parser(language: str) -> "Parser":
    """Return a cached tree-sitter parser for ``language``."""
    if language in _PARSERS:
        return _PARSERS[language]

    if Parser is None:
        raise ImportError("tree-sitter is required: uv add tree-sitter")

    # Prefer the dedicated grammar wheel when one is installed: it is the same
    # build the reference implementation uses, so chunk boundaries stay
    # comparable. Fall back to language-pack for everything else.
    if language == "rust":
        try:
            import tree_sitter_rust
            from tree_sitter import Language

            parser = Parser(language=Language(tree_sitter_rust.language()))

            _PARSERS[language] = parser
            return parser
        except ImportError:
            pass

    if language == "python":
        try:
            import tree_sitter_python
            from tree_sitter import Language

            parser = Parser(Language(tree_sitter_python.language()))

            _PARSERS[language] = parser
            return parser
        except ImportError:
            pass

    try:
        from tree_sitter_language_pack import get_parser
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "tree-sitter-language-pack is required: uv add tree-sitter-language-pack"
        ) from exc

    parser = get_parser(language)
    _PARSERS[language] = parser
    return parser


def _non_whitespace_prefix(src: bytes) -> list[int]:
    """Cumulative non-whitespace byte count, so node sizes are O(1) lookups."""
    return [0] + list(accumulate(1 if not chr(b).isspace() else 0 for b in src))


def _first_line(node) -> str:
    text = node.text.decode("utf8", "replace") if node.text else ""
    return text.split("\n", 1)[0].strip()


def _node_lines(node) -> tuple[int, int]:
    """1-based inclusive line span of a node.

    ``end_point`` is exclusive, so a node that ends at column 0 of the next
    line actually ends on the previous one.
    """
    start = node.start_point.row + 1
    row, column = node.end_point
    end = row if column == 0 and row > node.start_point.row else row + 1
    return start, end


TRIVIA_NODE_TYPES = {"line_comment", "block_comment", "attribute_item"}


class TreeSitterStructuralSplitter(TextSplitter):
    """Split code on syntax boundaries (cAST).

    Args:
        language: tree-sitter language used for structural splitting.
        max_chunk_size: budget in non-whitespace characters.
        chunk_expansion: prepend a file/symbol header to each chunk. Off by
            default; the paper keeps chunks self-contained.
        fallback_splitter: used for non-matching file types and unparseable
            content. Its ``call`` result is reused when it reports line numbers.
    """

    def __init__(
        self,
        language: str = "rust",
        max_chunk_size: int = 2000,
        chunk_expansion: bool = False,
        fallback_splitter: Optional[TextSplitter] = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.language = language
        self.max_chunk_size = max_chunk_size
        self.chunk_expansion = chunk_expansion
        self.fallback_splitter = fallback_splitter or TextSplitter(
            split_by="word",
            chunk_size=350,
            chunk_overlap=0,
        )

    # -- TextSplitter API ---------------------------------------------------

    def call(self, documents: list[Document]) -> list[Document]:
        split_docs: list[Document] = []
        for doc in documents:
            parent_meta = dict(doc.meta_data or {})
            chunks = self._chunks_for(doc)

            for i, chunk in enumerate(chunks):
                meta = dict(parent_meta)
                meta.update(chunk["meta"])
                split_docs.append(
                    Document(
                        text=chunk["text"],
                        meta_data=meta,
                        parent_doc_id=doc.id,
                        order=i,
                        vector=[],
                    )
                )
        return split_docs

    def _chunks_for(self, doc: Document) -> list[dict]:
        text = doc.text or ""
        if not text.strip():
            return []

        meta = doc.meta_data or {}
        file_path = meta.get("file_path", "")
        language = (
            CODE_EXTENSIONS.get(Path(file_path).suffix.lower()) if file_path else None
        )

        if language == self.language:
            try:
                return self._structural_chunks(text, language, file_path)
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Structural split failed for %s: %s", file_path, exc)

        return self._fallback_chunks(doc)

    # -- structural ---------------------------------------------------------

    def _structural_chunks(
        self, text: str, language: str, file_path: str
    ) -> list[dict]:
        parser = _get_parser(language)
        src = text.encode("utf8")
        root = parser.parse(src).root_node

        prefix = _non_whitespace_prefix(src)

        def size(node) -> int:
            return prefix[node.end_byte] - prefix[node.start_byte]

        definition_types = DEFINITION_NODE_TYPES.get(language, set())

        # Recursive split-then-merge. `ancestors` is carried down so each chunk
        # knows the definitions that enclose it.
        def split(nodes, ancestors: tuple) -> list[tuple[list, tuple]]:
            windows: list[tuple[list, tuple]] = []
            current: list = []
            current_size = 0

            def flush() -> list:
                """Emit the current window, returning trailing trivia.

                A doc comment or attribute belongs to the item that follows it,
                so ending a chunk on one strands it with unrelated code. Carry
                those nodes into the next window instead.
                """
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

                if node_size > self.max_chunk_size:
                    carry = flush()
                    if node.child_count:
                        children = split(node.children, ancestors + (node,))
                        merged = merge(children)
                        if carry and merged:
                            # The trivia precedes the first child, so it is
                            # contiguous with that child's window.
                            merged[0] = (carry + merged[0][0], merged[0][1])
                        windows.extend(merged)
                    else:
                        # An indivisible leaf larger than the budget: keep it.
                        windows.append((carry + [node], ancestors))
                    continue

                if current and current_size + node_size > self.max_chunk_size:
                    current = flush()
                    current_size = sum(size(n) for n in current)

                current.append(node)
                current_size += node_size

            carry = flush()
            if carry:
                # Trailing trivia at the end of a file has nothing to attach to.
                windows.append((carry, ancestors))
            return windows

        def merge(windows: list[tuple[list, tuple]]) -> list[tuple[list, tuple]]:
            """Greedily re-merge adjacent sibling windows created by recursion.

            Windows stay contiguous in source order, so merging across a
            recursion boundary is safe; the breadcrumb comes from the first
            node of the merged window.
            """
            merged: list[tuple[list, tuple]] = []
            for nodes, ancestors in windows:
                if merged:
                    combined = merged[-1][0] + nodes
                    if sum(size(n) for n in combined) <= self.max_chunk_size:
                        merged[-1] = (combined, merged[-1][1])
                        continue
                merged.append((list(nodes), ancestors))
            return merged

        if size(root) <= self.max_chunk_size:
            windows = [([root], ())]
        else:
            windows = split(root.children, ())

        chunks: list[dict] = []
        for nodes, ancestors in windows:
            first, last = nodes[0], nodes[-1]
            start_line, _ = _node_lines(first)
            _, end_line = _node_lines(last)
            chunk_text = src[first.start_byte : last.end_byte].decode("utf8", "replace")
            symbols = [
                _first_line(node) for node in ancestors if node.type in definition_types
            ]
            if self.chunk_expansion and file_path:
                header = f"// File: {file_path}"
                if symbols:
                    header += "\n// In: " + " > ".join(symbols)
                chunk_text = f"{header}\n\n{chunk_text}"
            chunks.append(
                {
                    "text": chunk_text,
                    "meta": {
                        "start_line": start_line,
                        "end_line": end_line,
                        "node_count": len(nodes),
                        "symbols": symbols,
                    },
                }
            )
        return chunks

    # -- fallback -----------------------------------------------------------

    def _fallback_chunks(self, doc: Document) -> list[dict]:
        """Word-split non-code files, keeping any line numbers the fallback knows."""
        results = self.fallback_splitter.call([doc])
        chunks = [{"text": d.text, "meta": dict(d.meta_data or {})} for d in results]
        if chunks and "start_line" not in chunks[0]["meta"]:
            for chunk, (start, end) in zip(
                chunks, self._locate_lines([c["text"] for c in chunks], doc.text or "")
            ):
                if start is not None:
                    chunk["meta"]["start_line"] = start
                    chunk["meta"]["end_line"] = end
        return chunks

    @staticmethod
    def _locate_lines(
        texts: list[str], source: str
    ) -> list[tuple[int | None, int | None]]:
        lines = [ln.strip() for ln in source.splitlines()]
        spans: list[tuple[int | None, int | None]] = []
        cursor = 0
        for text in texts:
            body = [ln.strip() for ln in text.splitlines() if ln.strip()]
            if not body:
                spans.append((None, None))
                continue
            try:
                start = lines.index(body[0], cursor)
            except ValueError:
                try:
                    start = lines.index(body[0])
                except ValueError:
                    spans.append((None, None))
                    continue
            end = start
            for offset in range(start, len(lines)):
                if lines[offset] == body[-1]:
                    end = offset
                    break
            spans.append((start + 1, end + 1))
            cursor = start
        return spans
