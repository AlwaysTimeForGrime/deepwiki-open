"""Convert AST column offsets to SCIP character units.

``ast`` reports ``col_offset`` as a UTF-8 byte offset; SCIP occurrence ranges
count characters in the document's ``position_encoding`` (UTF-8, UTF-16 or
UTF-32 code units from line start). They agree for ASCII and for UTF-8, and
diverge on any line containing non-ASCII text — where the join silently drops
edges. Pyrefly emits UTF-8 today, but the conversion is cheap insurance.
"""

from __future__ import annotations

from . import scip_pb2


def ast_col_to_scip(line_text: str, byte_col: int, encoding: int) -> int:
    """AST byte column -> SCIP character offset for one source line."""
    if encoding in (
        scip_pb2.UnspecifiedPositionEncoding,  # pyrefly: ignore[missing-attribute]
        scip_pb2.UTF8CodeUnitOffsetFromLineStart,  # pyrefly: ignore[missing-attribute]
    ):
        return byte_col
    prefix = line_text.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore")
    # pyrefly: ignore[missing-attribute]
    if encoding == scip_pb2.UTF16CodeUnitOffsetFromLineStart:
        return len(prefix.encode("utf-16-le")) // 2
    # pyrefly: ignore[missing-attribute]
    if encoding == scip_pb2.UTF32CodeUnitOffsetFromLineStart:
        return len(prefix)
    return byte_col
