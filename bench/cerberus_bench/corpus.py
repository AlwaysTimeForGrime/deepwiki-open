"""Deterministic source discovery and corpus construction."""

from __future__ import annotations

import fnmatch
import os
from collections.abc import Iterable, Sequence
from pathlib import Path

from .chunking import Chunker
from .models import Corpus
from .source import SourceLoader

DEFAULT_EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "target",
    "vendor",
    "dist",
    "build",
    ".next",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

DEFAULT_EXCLUDED_GLOBS = (
    "*.lock",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "*.min.js",
    "*.min.css",
    "*.generated.*",
)


def discover_files(
    repository: str | Path,
    *,
    suffixes: Sequence[str] = (".rs",),
    stride: int = 1,
    max_files: int | None = None,
    exclude: Sequence[str] = (),
) -> list[Path]:
    """Discover source files in deterministic path order.

    Directory pruning is part of the contract: build output, VCS metadata,
    vendored dependencies, and package managers must not enter the corpus.
    """
    if stride < 1:
        raise ValueError("stride must be positive")
    if max_files is not None and max_files < 1:
        raise ValueError("max_files must be positive")
    root = Path(repository).resolve()
    if not root.is_dir():
        raise ValueError(f"repository is not a directory: {root}")

    normalized = {suffix.lower() for suffix in suffixes}
    extra_patterns = tuple(exclude) + DEFAULT_EXCLUDED_GLOBS
    files: list[Path] = []

    for current, dirs, names in os.walk(root):
        dirs[:] = sorted(
            name
            for name in dirs
            if name not in DEFAULT_EXCLUDED_DIRS
            and not _excluded(Path(current) / name, root, extra_patterns)
        )
        for name in sorted(names):
            path = Path(current) / name
            if path.suffix.lower() not in normalized:
                continue
            if _excluded(path, root, extra_patterns):
                continue
            if path.is_file() and not path.is_symlink():
                files.append(path)

    selected = files[::stride]
    return selected[:max_files] if max_files is not None else selected


def _excluded(path: Path, root: Path, patterns: Sequence[str]) -> bool:
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        return True
    return any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)


def build_corpus(
    repository: str | Path,
    *,
    files: Iterable[str | Path],
    chunker: Chunker,
) -> Corpus:
    loader = SourceLoader(repository)
    sources = tuple(loader.load(path) for path in files)
    chunks = tuple(chunk for source in sources for chunk in chunker.chunk(source))
    return Corpus(files=sources, chunks=chunks)
