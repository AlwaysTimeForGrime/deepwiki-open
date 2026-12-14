"""Repository paths shared by the graph writers.

The writers used to carry absolute paths to one checkout. Every module now
derives them from its own location, so the package works from a clone.
"""

from __future__ import annotations

from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
BENCH = PACKAGE.parent.parent
REPO = BENCH.parent


def module_of(path: Path, root: Path) -> str:
    """Dotted module name for a file under ``root`` (``__init__`` collapses)."""
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)
