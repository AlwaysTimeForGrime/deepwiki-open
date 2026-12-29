"""Convert AST column offsets to SCIP character units."""

from __future__ import annotations

import ast
from typing import NewType

from ..model.scip.index import (
    UNSPECIFIED_POSITION_ENCODING,
    UTF8_CODE_UNIT_OFFSET_FROM_LINE_START,
    UTF16_CODE_UNIT_OFFSET_FROM_LINE_START,
    UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
)

LineNumber = NewType("LineNumber", int)
AstByteCol = NewType("AstByteCol", int)
ScipCol = NewType("ScipCol", int)

type AstPosition = tuple[LineNumber, AstByteCol]
type ScipPosition = tuple[LineNumber, ScipCol]


def callee_token_pos(node: ast.AST) -> AstPosition | None:
    """``(line, byte-col)`` of the terminal name token in a call expression."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        if node.end_col_offset is None:
            return None
        return (
            LineNumber(node.end_lineno or node.lineno),
            AstByteCol(node.end_col_offset - len(node.attr.encode("utf-8"))),
        )
    if isinstance(node, ast.Name):
        return LineNumber(node.lineno), AstByteCol(node.col_offset)
    return None


def ast_col_to_scip(line_text: str, byte_col: AstByteCol, encoding: int) -> ScipCol:
    """Convert an AST UTF-8 byte offset into SCIP character units."""
    if encoding in (
        UNSPECIFIED_POSITION_ENCODING,
        UTF8_CODE_UNIT_OFFSET_FROM_LINE_START,
    ):
        return ScipCol(byte_col)
    encoded = line_text.encode("utf-8")
    prefix = encoded[slice(0, byte_col)].decode("utf-8", errors="ignore")
    if encoding == UTF16_CODE_UNIT_OFFSET_FROM_LINE_START:
        return ScipCol(len(prefix.encode("utf-16-le")) // 2)
    if encoding == UTF32_CODE_UNIT_OFFSET_FROM_LINE_START:
        return ScipCol(len(prefix))
    return ScipCol(byte_col)


def ast_pos_to_scip(
    pos: AstPosition, lines: list[str], encoding: int
) -> ScipPosition:
    """Convert an AST ``(line, byte-col)`` position into SCIP coordinates."""
    line, col = pos
    if 1 <= line <= len(lines):
        return line, ast_col_to_scip(lines[line - 1], col, encoding)
    return line, ScipCol(col)


__all__ = [
    "AstByteCol",
    "AstPosition",
    "LineNumber",
    "ScipCol",
    "ScipPosition",
    "ast_col_to_scip",
    "ast_pos_to_scip",
    "callee_token_pos",
]
