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
import re
import sys
from pathlib import Path, PurePosixPath

from docutils import nodes
from docutils.core import publish_doctree

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = REPO_ROOT / "docs"

# myst-parser emits internal .md/.myst.md links as ``problematic`` nodes, not
# ``reference`` nodes, so the AST pass below never sees them. This regex pass
# covers inline links and reference-style definitions directly.
_INLINE_LINK_RE = re.compile(r"(?<!!)\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+\"[^\"]*\")?\s*\)")
_REFDEF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(<[^>]+>|\S+?)(?:\s+\"[^\"]*\")?\s*$")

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


_MYST_TARGET_RE = re.compile(r"^\(([^)]+)\)\s*=$")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.*)$")
_MD_SUFFIXES = {".md"}


def _slugify_heading(text: str) -> str:
    """GitHub/MyST-style heading slug: lowercase, punctuation stripped, spaces to dashes."""
    text = re.sub(r"[`*_[\]]", "", text).strip().lower()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    return re.sub(r"[\s_]+", "-", text).strip("-")


def _anchors_for(path: Path) -> set[str]:
    """Collect linkable anchors: ATX heading slugs (with dedup suffixes) and MyST ``(name)=`` targets."""
    anchors: set[str] = set()
    slug_counts: dict[str, int] = {}
    in_fence = False
    fence_marker = ""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return anchors
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            marker = stripped[:3]
            if not in_fence:
                in_fence, fence_marker = True, marker
            elif marker == fence_marker:
                in_fence = False
            continue
        if in_fence:
            continue
        target = _MYST_TARGET_RE.match(stripped)
        if target:
            anchors.add(target.group(1).strip())
            continue
        heading = _HEADING_RE.match(stripped)
        if heading:
            slug = _slugify_heading(heading.group(1))
            if not slug:
                continue
            count = slug_counts.get(slug, 0)
            slug_counts[slug] = count + 1
            anchors.add(slug if count == 0 else f"{slug}-{count}")
    return anchors


_anchor_cache: dict[Path, set[str]] = {}


def _cached_anchors(path: Path) -> set[str]:
    resolved = path.resolve()
    if resolved not in _anchor_cache:
        _anchor_cache[resolved] = _anchors_for(resolved)
    return _anchor_cache[resolved]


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


def _markdown_link_errors(file_path: Path) -> list[str]:
    """Verify relative ``](...)`` and ``]: ...`` targets exist on disk."""
    errors: list[str] = []
    base_dir = file_path.parent
    in_fence = False
    fence_marker = ""

    for lineno, line in enumerate(
        file_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            marker = stripped[:3]
            if not in_fence:
                in_fence, fence_marker = True, marker
            elif marker == fence_marker:
                in_fence = False
            continue
        if in_fence:
            continue

        targets = [m.group(1) for m in _INLINE_LINK_RE.finditer(line)]
        refdef = _REFDEF_RE.match(line)
        if refdef:
            targets.append(refdef.group(1))

        for raw in targets:
            refuri = raw[1:-1] if raw.startswith("<") and raw.endswith(">") else raw
            path_part, frag = _strip_fragment(refuri)
            if _is_absolute_url(path_part):
                continue
            if not path_part:
                # Intra-page anchor (e.g. [text](#section)); validate against this file.
                if frag and frag not in _cached_anchors(file_path):
                    errors.append(
                        f"{file_path}:{lineno}: broken anchor: #{frag}"
                    )
                continue
            target = (base_dir / path_part).resolve()
            if not target.exists():
                errors.append(f"{file_path}:{lineno}: broken link: {refuri}")
                continue
            if (
                frag
                and target.suffix in _MD_SUFFIXES
                and frag not in _cached_anchors(target)
            ):
                errors.append(
                    f"{file_path}:{lineno}: broken anchor: {refuri}"
                )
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
        errors.extend(_markdown_link_errors(file_path))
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
