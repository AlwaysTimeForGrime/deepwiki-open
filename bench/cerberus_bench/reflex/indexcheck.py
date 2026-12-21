"""Guard against internally inconsistent pyrefly SCIP indexes.

A pyrefly index can come out with definitions under one project identity and
references under another (e.g. produced from the wrong working directory).
Every symbol then looks external, which silently produces plausible but wrong
edges — `calls` writes 0 and prints `done: 0`, indistinguishable from "there are
no call sites" (round 12, failure 2).

Every writer that consumes a SCIP index should call `require_consistent` right
after parsing, before deriving anything.
"""

from __future__ import annotations


# pyrefly: ignore[implicit-any-parameter]
def ref_def_overlap(index) -> tuple[int, int, int]:
    """(definitions, references, references that resolve to a definition)."""
    defs = {
        occ.symbol
        for doc in index.documents
        for occ in doc.occurrences
        if occ.symbol_roles & 1
    }
    refs = {
        occ.symbol
        for doc in index.documents
        for occ in doc.occurrences
        if not occ.symbol_roles & 1
    }
    return len(defs), len(refs), len(refs & defs)


# pyrefly: ignore[implicit-any-parameter]
def require_consistent(index, scip: str) -> None:
    """Refuse to run when references mostly resolve to nothing."""
    defs, refs, overlap = ref_def_overlap(index)
    if refs and overlap < refs // 2:
        raise SystemExit(
            f"{scip}: references resolve to {overlap} of {refs} definitions "
            f"({defs} defined) — the index is inconsistent, rebuild it with an "
            f"explicit -c <pyrefly.toml> and the project root as cwd"
        )
