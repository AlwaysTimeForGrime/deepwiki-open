"""Repository paths shared by Reflex stages and helpers."""

from __future__ import annotations

from pathlib import Path

#: Directory containing the Reflex package (``reflex/reflex``).
PACKAGE = Path(__file__).resolve().parent.parent
#: The reflex project root (``reflex``).
REFLEX = PACKAGE.parent
#: The repository root (the parent of ``reflex``).
REPO = REFLEX.parent
#: The sibling bench project root (``bench``).
BENCH = REPO / "bench"


def module_of(path: Path, root: Path) -> str:
    """Return the dotted module name for ``path`` relative to ``root``.

    The path is relativized against ``root``, stripped of its suffix, and
    joined with dots. A trailing ``__init__`` component is dropped so package
    files resolve to the package name rather than ``...__init__``.
    """
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


__all__ = ["BENCH", "PACKAGE", "REFLEX", "REPO", "module_of"]
