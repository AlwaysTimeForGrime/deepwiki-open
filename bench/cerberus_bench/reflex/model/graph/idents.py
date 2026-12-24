"""Validate identifiers used in portable graph operations and queries."""

import re

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def safe_cypher_ident(name: str) -> str:
    """Validate a label, relationship type, or property identifier."""
    if not isinstance(name, str) or not _IDENT_RE.fullmatch(name):
        raise ValueError(f"invalid Cypher identifier: {name!r}")
    return name
