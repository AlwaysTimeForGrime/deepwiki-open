"""Small tree-sitter adapter for indexing top-level Rust symbols."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


class SymbolRecord(dict[str, Any]):
    """Mapping record with convenient attribute access for symbol fields."""

    @property
    def name(self) -> str:
        return self["name"]

    @property
    def kind(self) -> str:
        return self["kind"]

    @property
    def start_line(self) -> int:
        return self["start_line"]

    @property
    def end_line(self) -> int:
        return self["end_line"]

    @property
    def documentation(self) -> str | None:
        return self["documentation"]


class RustAstIndex:
    """Index top-level Rust functions, structs, and impl blocks."""

    def __init__(self, source: str | bytes) -> None:
        self.source = source.decode("utf-8", errors="replace") if isinstance(source, bytes) else source
        self.symbols = tuple(self._extract_symbols())

    def _extract_symbols(self) -> Iterator[SymbolRecord]:
        from tree_sitter import Language, Parser
        import tree_sitter_rust

        parser = Parser(Language(tree_sitter_rust.language()))
        tree = parser.parse(self.source.encode("utf-8"))
        root = tree.root_node
        for index, node in enumerate(root.named_children):
            kind = {
                "function_item": "function",
                "struct_item": "struct",
                "impl_item": "impl",
            }.get(node.type)
            if kind is None:
                continue
            name_node = node.child_by_field_name("name") or node.child_by_field_name("type")
            if name_node is None:
                continue
            yield SymbolRecord(
                # pyrefly: ignore[missing-attribute]
                name=name_node.text.decode("utf-8", errors="replace"),
                kind=kind,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
                documentation=self._documentation(root.named_children, index),
            )

    @staticmethod
    def _documentation(nodes: list[Any], item_index: int) -> str | None:
        comments: list[str] = []
        index = item_index - 1
        while index >= 0:
            node = nodes[index]
            if node.type not in {"line_comment", "block_comment"}:
                break
            text = node.text.decode("utf-8", errors="replace")
            if node.type == "line_comment" and text.startswith("///"):
                comments.append(text[3:].strip())
            elif node.type == "block_comment" and text.startswith("/**"):
                comments.append(text[3:-2].strip() if text.endswith("*/") else text[3:].strip())
            else:
                break
            index -= 1
        return "\n".join(reversed(comments)) or None
