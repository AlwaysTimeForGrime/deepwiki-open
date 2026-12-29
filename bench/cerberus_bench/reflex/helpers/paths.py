"""Repository paths shared by Reflex stages and helpers."""

from __future__ import annotations

from pathlib import Path

#: Directory containing the Reflex package (``bench/cerberus_bench/reflex``).
PACKAGE = Path(__file__).resolve().parent.parent
#: The bench project root (``bench``), two levels up from the package.
BENCH = PACKAGE.parent.parent
#: The repository root (the parent of ``bench``).
REPO = BENCH.parent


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


__all__ = ["BENCH", "PACKAGE", "REPO", "module_of"]
