"""Repository paths shared by the graph writers.

The writers used to carry absolute paths to one checkout. Every module now
derives them from its own location, so the package works from a clone.
"""

from __future__ import annotations

from pathlib import Path

#: Directory containing this module (``bench/cerberus_bench/reflex``).
PACKAGE = Path(__file__).resolve().parent
#: The bench project root (``bench``), two levels up from the package.
BENCH = PACKAGE.parent.parent
#: The repository root (the parent of ``bench``).
REPO = BENCH.parent


def module_of(path: Path, root: Path) -> str:
    """Return the dotted module name for ``path`` relative to ``root``.

    The path is relativized against ``root``, stripped of its suffix, and
    joined with dots. A trailing ``__init__`` component is dropped so package
    files resolve to the package name rather than ``...__init__``.

    Args:
        path: Absolute path of the Python file.
        root: Directory the module name should be relative to.

    Returns:
        The dotted module name, e.g. ``cerberus_bench.reflex.nodes``.

    Raises:
        ValueError: If ``path`` is not under ``root``.
    """
    # ``relative_to`` raises ValueError for files outside ``root``; callers
    # are expected to only pass in-tree paths.
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    # ``__init__.py`` represents the package itself, not a submodule.
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


__all__ = ["BENCH", "PACKAGE", "REPO", "module_of"]
