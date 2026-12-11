#!/usr/bin/env python3
"""Validate internal links across the docs/ corpus using MyST-native AST parsing.

Walks docs/**/*.{md,myst.md} (excluding archive/**, scratchpad/**, and generated
outputs), parses each with myst-parser via docutils, and verifies every internal
link target exists as a file. Reports broken links with file:line.

Exit codes:
  0 - all links valid
  1 - one or more broken links found

Zero external dependencies beyond myst-parser (already a repo dependency).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path, PurePosixPath

from docutils import nodes
from docutils.core import publish_doctree

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = REPO_ROOT / "docs"

# Relative paths excluded from link validation (same exclusions as iter_docs())
EXCLUDED_REL = {
    "llms.txt",
    "llms-full.txt",
    "index.myst.md",
}


def _iter_doc_files(docs_dir: Path) -> list[Path]:
    """Yield doc files to check, excluding archive/, scratchpad/, and generated outputs."""
    files: list[Path] = []
    for p in sorted(docs_dir.rglob("*.md")):
        rel = PurePosixPath(p.relative_to(docs_dir)).as_posix()
        if rel.startswith("archive/") or rel.startswith("scratchpad/"):
            continue
        if rel in EXCLUDED_REL:
            continue
        files.append(p)
    return files


def _is_absolute_url(refuri: str) -> bool:
    return refuri.startswith(("http://", "https://", "mailto:", "ftp://", "file://"))


def _strip_fragment(refuri: str) -> tuple[str, str | None]:
    """Split a URI into (path, fragment_or_None)."""
    if "#" in refuri:
        path, _, frag = refuri.partition("#")
        return path, frag or None
    return refuri, None


def check_links_in_file(file_path: Path) -> list[str]:
    """Parse one file and return a list of human-readable broken-link errors."""
    errors: list[str] = []

    try:
        # Suppress docutils stderr (reference resolution warnings are noisy;
        # we do our own file-existence check instead of relying on docutils)
        import contextlib
        import io

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            document = publish_doctree(
                file_path.read_text(encoding="utf-8"), parser="myst"
            )
    except Exception as exc:  # noqa: BLE001
        # If the file can't be parsed, report it but don't crash the whole sweep
        return [f"{file_path}: parse error: {exc}"]

    base_dir = file_path.parent

    for node in document.findall(nodes.reference):
        refuri = node.get("refuri")
        if not refuri or _is_absolute_url(refuri):
            continue

        path_part, _frag = _strip_fragment(refuri)
        if not path_part:
            # Anchor-only link (e.g. [text](#anchor)) — intra-page, skip file check
            continue

        target = (base_dir / path_part).resolve()
        if not target.exists():
            line = node.line or 0
            errors.append(f"{file_path}:{line}: broken link: {refuri}")

    # Also check image nodes
    for node in document.findall(nodes.image):
        uri = node.get("uri") or node.get("refuri")
        if not uri or _is_absolute_url(uri):
            continue
        path_part, _frag = _strip_fragment(uri)
        if not path_part:
            continue
        target = (base_dir / path_part).resolve()
        if not target.exists():
            line = node.line or 0
            errors.append(f"{file_path}:{line}: broken image: {uri}")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate internal links across docs/ corpus.")
    parser.add_argument("--repo", type=Path, default=None, help="Repository root path.")
    args = parser.parse_args(argv)

    repo = args.repo or REPO_ROOT
    docs_dir = repo / "docs"

    files = _iter_doc_files(docs_dir)
    all_errors: list[str] = []

    for file_path in files:
        errors = check_links_in_file(file_path)
        all_errors.extend(errors)

    if all_errors:
        for err in sorted(all_errors):
            print(err, file=sys.stderr)
        print(
            f"\n{len(all_errors)} broken link(s) found across {len(files)} file(s).",
            file=sys.stderr,
        )
        return 1

    print(f"All internal links valid across {len(files)} file(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
