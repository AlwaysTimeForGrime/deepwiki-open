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


def canonical_symbol(symbol: str) -> str:
    """Normalize a SCIP symbol whose module was referenced relatively.

    Pyrefly emits ``.module``/descriptor`` for symbols reached through
    ``from .. import x`` / ``from . import x``: the leading dot marks a
    project-relative module that never equals the canonical definition
    symbol (``module``/descriptor``, unquoted when single-segment). Every
    in-repo lookup must canonicalize occurrences or relative-import calls
    silently drop (calls.py) or leak into CALLS_EXTERNAL (external_scip.py).

    ``.stats``/f().`` -> ``stats``/f().`` ; ``.runners.helpers``/f().``
    -> ```runners.helpers``/f().`` (backticks kept for multi-segment modules).

    Args:
        symbol: A raw SCIP symbol string.

    Returns:
        The canonical form used by definition occurrences, or ``symbol``
        unchanged when no leading-dot module is present.
    """
    i = symbol.find("`")
    if i < 0:
        return symbol
    j = symbol.find("`", i + 1)
    if j < 0 or symbol[j + 1 : j + 2] != "/":
        return symbol
    mod = symbol[i + 1 : j]
    if not mod.startswith("."):
        return symbol
    mod = mod.lstrip(".")
    if not mod:
        return symbol
    replacement = mod if "." not in mod else f"`{mod}`"
    return symbol[:i] + replacement + symbol[j + 1 :]


# pyrefly: ignore[implicit-any-parameter]
def ref_def_overlap(index) -> tuple[int, int, int]:
    """Count symbol definitions, references, and their overlap.

    Walks every occurrence in every document of the SCIP ``index`` and splits
    them by role: occurrences carrying the definition bit (``symbol_roles & 1``)
    are definitions, the rest are references. The overlap is the number of
    distinct symbols that appear as both a definition and at least one
    reference.

    Args:
        index: A parsed SCIP :class:`Index` protobuf.

    Returns:
        A ``(definitions, references, references that resolve to a
        definition)`` tuple of distinct-symbol counts.
    """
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
    """Refuse to run when references mostly resolve to nothing.

    A consistent index has most reference symbols also defined somewhere in
    the project. When fewer than half of the referenced symbols resolve to a
    definition, the index was almost certainly produced against the wrong
    project identity or working directory, and any derived edges would be
    silently empty.

    Args:
        index: A parsed SCIP :class:`Index` protobuf.
        scip: Path or label of the index file, used in the error message.

    Raises:
        SystemExit: If the index is internally inconsistent, with a message
            explaining how to rebuild it.
    """
    defs, refs, overlap = ref_def_overlap(index)
    if refs and overlap < refs // 2:
        raise SystemExit(
            f"{scip}: references resolve to {overlap} of {refs} definitions "
            f"({defs} defined) — the index is inconsistent, rebuild it with an "
            f"explicit -c <pyrefly.toml> and the project root as cwd"
        )
