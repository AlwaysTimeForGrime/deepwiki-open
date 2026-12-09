"""Markdown-aware claim extraction using the Helix markdown grammar.

Rules:
  - headings set the section context and are not claims;
  - paragraphs and list items become claims (split into sentences when long);
  - block quotes behave like paragraphs;
  - fenced code blocks are skipped;
  - tables are skipped for now.

    python markdown_claims.py answer.md
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import warnings
from pathlib import Path

from tree_sitter import Language, Parser

warnings.filterwarnings("ignore")

GRAMMARS = Path(os.environ.get("HELIX_GRAMMARS", r"C:\Projects\helix\runtime\grammars"))
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`\"'(])")
SKIP = {"fenced_code_block", "pipe_table", "html_block", "thematic_break"}


def load_parser() -> Parser:
    lib = ctypes.CDLL(str(GRAMMARS / "markdown.dll"))
    fn = getattr(lib, "tree_sitter_markdown")
    fn.restype = ctypes.c_void_p
    return Parser(Language(fn()))


def node_text(node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def split_claims(text: str) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text).strip()
    if not text:
        return []
    parts = SENTENCE.split(text)
    if len(parts) == 1:
        return [text]
    return [part.strip() for part in parts if part.strip()]


def extract_claims(text: str, source_name: str = "") -> list[dict]:
    parser = load_parser()
    source = text.encode("utf-8")
    root = parser.parse(source).root_node
    claims: list[dict] = []
    section = ""

    def emit(node, block: str, current_section: str) -> None:
        body = node_text(node, source)
        for claim in split_claims(body):
            claims.append(
                {
                    "claim": claim,
                    "section": current_section,
                    "block": block,
                    "start": node.start_point[0] + 1,
                    "end": node.end_point[0] + 1,
                    "source": source_name,
                }
            )

    def visit(node, current_section: str) -> str:
        if node.type in ("atx_heading", "setext_heading"):
            heading = node_text(node, source).strip().lstrip("#").strip()
            return heading or current_section
        if node.type == "paragraph":
            emit(node, "paragraph", current_section)
            return current_section
        if node.type == "list_item":
            for child in node.children:
                if child.type == "paragraph":
                    emit(child, "list_item", current_section)
                elif child.type in ("list", "block_quote"):
                    visit(child, current_section)
            return current_section
        if node.type == "block_quote":
            for child in node.children:
                visit(child, current_section)
            return current_section
        if node.type in SKIP:
            return current_section
        for child in node.children:
            current_section = visit(child, current_section)
        return current_section

    visit(root, section)
    return claims


def main() -> int:
    path = Path(sys.argv[1])
    claims = extract_claims(path.read_text(encoding="utf-8"), path.name)
    print(json.dumps(claims, indent=1))
    print(f"# {len(claims)} claims", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
