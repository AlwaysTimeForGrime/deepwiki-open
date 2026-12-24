"""Convert AST column offsets to SCIP character units.

``ast`` reports ``col_offset`` as a UTF-8 byte offset; SCIP occurrence ranges
count characters in the document's ``position_encoding`` (UTF-8, UTF-16 or
UTF-32 code units from line start). They agree for ASCII and for UTF-8, and
diverge on any line containing non-ASCII text — where the join silently drops
edges. Pyrefly emits UTF-8 today, but the conversion is cheap insurance.
"""

from __future__ import annotations

import ast
from collections.abc import Sequence
from typing import NewType

from .model.scip.index import (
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
    """``(line, byte-col)`` of the terminal name token in a call expression.

    For ``obj.méthode()`` the position points at ``méthode`` — the token SCIP
    resolves — not at ``obj``. Columns are AST byte offsets, so the attribute
    name's length must be measured in UTF-8 bytes: ``end_col_offset -
    len(attr)`` under-counts by one per non-ASCII character and the join to
    the SCIP occurrence silently drops the edge.

    Args:
        node: An ``ast.Call.func`` expression, or any expression that may
            contain a call (``ast.Call`` nodes are unwrapped to their func).

    Returns:
        ``(lineno, col_offset)`` in AST coordinates, or ``None`` when the
        expression has no terminal name token (subscripts, lambdas, ...).
    """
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
    """Convert an AST column offset into SCIP position units.

    ``ast`` reports ``col_offset`` as a UTF-8 byte offset measured from the
    start of the line. SCIP occurrence ranges instead count characters in the
    document's declared ``position_encoding``: UTF-8 code units, UTF-16 code
    units, or UTF-32 code units. The values coincide for ASCII-only text and
    for UTF-8 encoding; they diverge on lines containing non-ASCII characters.

    Args:
        line_text: The full source line containing the occurrence, used to
            decode the byte prefix into characters.
        byte_col: The ``col_offset`` reported by ``ast`` — a UTF-8 byte offset
            from the start of ``line_text``.
        encoding: The SCIP ``PositionEncoding`` enum value describing which
            character unit SCIP expects for this document.

    Returns:
        The column offset expressed in the requested SCIP character units.
        For UTF-8 (or an unspecified encoding) this is simply ``byte_col``.
    """
    if encoding in (
        UNSPECIFIED_POSITION_ENCODING,
        UTF8_CODE_UNIT_OFFSET_FROM_LINE_START,
    ):
        return ScipCol(byte_col)
    # Decode only the bytes preceding the column so multi-byte characters are
    # counted by their character value rather than their byte length.
    encoded = line_text.encode("utf-8")
    prefix = encoded[slice(0, byte_col)].decode("utf-8", errors="ignore")
    if encoding == UTF16_CODE_UNIT_OFFSET_FROM_LINE_START:
        # Each UTF-16 code unit is two bytes; surrogate pairs count as two.
        return ScipCol(len(prefix.encode("utf-16-le")) // 2)
    if encoding == UTF32_CODE_UNIT_OFFSET_FROM_LINE_START:
        # Each UTF-32 code unit is one code point, so the character count
        # of the decoded prefix is already the desired offset.
        return ScipCol(len(prefix))
    return ScipCol(byte_col)


def ast_pos_to_scip(
    pos: AstPosition, lines: Sequence[str], encoding: int
) -> ScipPosition:
    """Convert a position, preserving the byte column if its source line is missing."""
    line, col = pos
    if line <= len(lines):
        return line, ast_col_to_scip(lines[line - 1], col, encoding)
    return line, ScipCol(col)
