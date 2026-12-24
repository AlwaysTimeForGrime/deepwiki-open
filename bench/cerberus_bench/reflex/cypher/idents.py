"""Cypher identifier validation shared by statement builders."""

from __future__ import annotations

import re

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def safe_cypher_ident(name: str) -> str:
    """Validate that ``name`` is a safe Cypher label/relationship/property identifier."""
    if not _IDENT_RE.fullmatch(name):
        raise ValueError(f"invalid Cypher identifier: {name!r}")
    return name


__all__ = ["safe_cypher_ident"]
