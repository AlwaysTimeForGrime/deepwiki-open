import ctypes
from pathlib import Path
from typing import List, Optional

from adalflow.components.data_process.text_splitter import TextSplitter
from adalflow.core.types import Document

try:
    from tree_sitter import Language, Parser
except ImportError:
    Language = None  # type: ignore
    Parser = None    # type: ignore


HELIX_GRAMMAR_DIR = Path(
    r"C:\Users\ubuntu\AppData\Roaming\helix\runtime\grammars"
)

# tree-sitter Rust grammar node types treated as atomic structural units.
# These match the actual node kinds emitted by tree-sitter-rust (verified
# against Helix's rust.dll): function_item, impl_item, foreign_mod_item, etc.
STRUCTURAL_NODE_TYPES = {
    "function_item",
    "struct_item",
    "enum_item",
    "trait_item",
    "impl_item",
    "mod_item",
    "use_declaration",
    "const_item",
    "static_item",
    "type_item",
    "macro_definition",
    "foreign_mod_item",
}


def _load_tree_sitter_language(dll_path: Path, language: str) -> Language:
    """Load a tree-sitter language from a Helix-built grammar DLL.

    tree-sitter Python 0.20+ no longer accepts a file path in Language();
    instead we load the DLL via ctypes, extract the TSLanguage* pointer from
    the tree_sitter_<language> export, and pass it as an integer.
    """
    dll = ctypes.CDLL(str(dll_path))
    get_language = getattr(dll, f"tree_sitter_{language}")
    get_language.restype = ctypes.c_void_p
    get_language.argtypes = []
    lang_ptr = get_language()
    return Language(lang_ptr)


def _find_grammar_dll(language: str, grammar_dir: Path = HELIX_GRAMMAR_DIR) -> Optional[Path]:
    """Locate a Helix-built tree-sitter grammar DLL for the given language."""
    candidates = [
        grammar_dir / f"tree-sitter-{language}.dll",
        grammar_dir / f"{language}.dll",        # e.g. rust.dll
        grammar_dir / f"tree-sitter-{language}.so",
        grammar_dir / f"{language}.so",
    ]
    for p in candidates:
        if p.exists():
            return p
    if grammar_dir.exists():
        for p in grammar_dir.glob(f"*{language}*.dll"):
            return p
    return None


class TreeSitterStructuralSplitter(TextSplitter):
    """
    Splits code by tree-sitter syntax nodes (functions, structs, impls, etc.)
    instead of arbitrary word counts. Uses a split-then-merge algorithm:
    structural nodes are collected, then adjacent siblings are merged until
    approaching max_chunk_tokens. Oversized single nodes fall back to word
    splitting. chunk_expansion prepends file path and parent context headers.

    Non-code files fall back to word-based splitting.
    """

    def __init__(
        self,
        language: str = "rust",
        max_chunk_tokens: int = 800,
        overlap_lines: int = 20,
        chunk_expansion: bool = True,
        grammar_dir: Optional[Path] = None,
        fallback_splitter: Optional[TextSplitter] = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        if Language is None or Parser is None:
            raise ImportError(
                "tree-sitter Python package is required: pip install tree-sitter"
            )

        self.language = language
        self.max_chunk_tokens = max_chunk_tokens
        self.overlap_lines = overlap_lines
        self.chunk_expansion = chunk_expansion

        dll_path = _find_grammar_dll(language, grammar_dir or HELIX_GRAMMAR_DIR)
        if dll_path is None:
            raise FileNotFoundError(
                f"No tree-sitter grammar DLL for '{language}' found in {grammar_dir or HELIX_GRAMMAR_DIR}"
            )

        self._language = _load_tree_sitter_language(dll_path, language)
        self.parser = Parser(language=self._language)

        self.fallback_splitter = fallback_splitter or TextSplitter(
            split_by="word",
            chunk_size=max_chunk_tokens,
            chunk_overlap=0,
        )

    def call(self, documents: List[Document]) -> List[Document]:
        split_docs: List[Document] = []
        for doc in documents:
            file_path = (doc.meta_data or {}).get("file_path", "")
            if self._is_code_file(file_path):
                chunks = self._structural_split(doc.text, doc.meta_data or {})
            else:
                chunks = self._fallback_split(doc.text, doc.meta_data or {})

            for i, chunk_text in enumerate(chunks):
                meta = dict(doc.meta_data or {})
                split_docs.append(
                    Document(
                        text=chunk_text,
                        meta_data=meta,
                        parent_doc_id=doc.id,
                        order=i,
                        vector=[],
                    )
                )
        return split_docs

    def _structural_split(self, text: str, meta: dict) -> List[str]:
        tree = self.parser.parse(bytes(text, "utf8"))
        root = tree.root_node

        # Collect direct children that are structural units
        nodes = [c for c in root.children if c.type in STRUCTURAL_NODE_TYPES]

        if not nodes:
            return (
                self._fallback_split(text, meta)
                if self._count_tokens(text) > self.max_chunk_tokens
                else [text]
            )

        chunks: List[str] = []
        current: List[str] = []
        current_tokens = 0

        file_path = meta.get("file_path", "")

        def flush():
            nonlocal current, current_tokens
            if current:
                merged = "\n".join(current)
                if self.chunk_expansion and file_path:
                    merged = self._inject_headers(merged, meta)
                chunks.append(merged)
                # keep overlap_lines from the end for continuity
                current = current[-self.overlap_lines:]
                current_tokens = sum(self._count_tokens(c) for c in current)

        for node in nodes:
            node_text = text[node.start_byte:node.end_byte]
            node_tokens = self._count_tokens(node_text)

            # Single node too big → fall back to word splitting inside it
            if node_tokens > self.max_chunk_tokens:
                flush()
                chunks.extend(self._fallback_split(node_text, meta))
                continue

            if current_tokens + node_tokens > self.max_chunk_tokens and current:
                flush()

            current.append(node_text)
            current_tokens += node_tokens

        flush()
        return chunks if chunks else [text]

    def _inject_headers(self, chunk_text: str, meta: dict) -> str:
        """Prepend file path and parent context headers to a chunk."""
        file_path = meta.get("file_path", "")
        lines = [f"// File: {file_path}"]
        title = meta.get("title", "")
        if title and title != file_path:
            lines.append(f"// Title: {title}")
        lines.append("")
        return "\n".join(lines) + "\n" + chunk_text

    def _fallback_split(self, text: str, meta: dict) -> List[str]:
        """Word-based fallback for non-code files or oversized AST nodes."""
        raw_chunks = self.fallback_splitter.split_text(text)
        if self.chunk_expansion and meta.get("file_path"):
            file_path = meta["file_path"]
            titled = []
            for c in raw_chunks:
                titled.append(
                    f"// File: {file_path}\n\n{c}"
                )
            return titled
        return raw_chunks

    def _count_tokens(self, text: str) -> int:
        import tiktoken

        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))

    def _is_code_file(self, path: str) -> bool:
        code_exts = {
            ".rs", ".py", ".js", ".ts", ".jsx", ".tsx", ".go",
            ".cpp", ".c", ".h", ".hpp", ".java", ".rb", ".cxx", ".cc",
        }
        return any(path.lower().endswith(ext) for ext in code_exts)
