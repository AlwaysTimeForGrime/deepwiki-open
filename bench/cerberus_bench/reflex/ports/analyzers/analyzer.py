"""Static analyzer port contracts and source-manifest value capture."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Protocol, TypedDict

from ...model.evidence.contracts import (
    AnalyzerArtifact,
    EvidenceBatch,
    SourceFile,
    manifest_fingerprint,
)

_SKIP_DIRS = frozenset({".venv", "__pycache__", "_build", "data"})


class SourceManifestEntry(TypedDict):
    """Canonical source-file manifest entry."""

    path: str
    sha256: str
    bytes: int


@dataclass(frozen=True)
class SourceSnapshot:
    """Deterministic Python source snapshot shared by analyzer ports and adapters."""

    project: str
    files: tuple[SourceFile, ...]
    source_fingerprint: str
    language: str = "python"
    include_tests: bool = False
    file_selection_policy: str = "root-relative-python"
    root_diagnostic: str | None = None

    @classmethod
    def from_root(
        cls,
        root: Path,
        *,
        project: str,
        include_tests: bool = False,
        file_selection_policy: str = "root-relative-python",
    ) -> SourceSnapshot:
        """Capture all eligible Python files under ``root``."""
        resolved_root = root.resolve()

        def _path_sort_key(path: Path) -> str:
            return path.relative_to(resolved_root).as_posix()

        paths: list[tuple[str, Path]] = []
        for path in sorted(resolved_root.rglob("*.py"), key=_path_sort_key):
            rel = path.relative_to(resolved_root)
            if any(part in _SKIP_DIRS for part in rel.parts):
                continue
            if not include_tests and rel.name.startswith("test_"):
                continue
            paths.append((rel.as_posix(), path))
        return cls.from_paths(
            project,
            paths,
            include_tests=include_tests,
            file_selection_policy=file_selection_policy,
            root_diagnostic=resolved_root.as_posix(),
        )

    @classmethod
    def from_paths(
        cls,
        project: str,
        paths: Iterable[tuple[str, Path]],
        *,
        include_tests: bool | None = None,
        file_selection_policy: str = "root-relative-python",
        root_diagnostic: str | None = None,
    ) -> SourceSnapshot:
        """Validate, normalize, and capture explicit relative ``(path, disk_path)`` pairs."""
        normalized: list[tuple[str, Path]] = []
        seen: set[str] = set()
        for raw_relative, disk_path in paths:
            posix_text = raw_relative.replace("\\", "/")
            if not posix_text:
                raise ValueError(f"relative path must be non-empty: {raw_relative!r}")
            win = PureWindowsPath(raw_relative)
            rel = PurePosixPath(posix_text)
            name = rel.as_posix()
            if (
                win.is_absolute()
                or bool(win.drive)
                or rel.is_absolute()
                or ".." in rel.parts
                or not name
                or name == "."
            ):
                raise ValueError(f"invalid relative path: {raw_relative!r}")
            if name in seen:
                raise ValueError(f"duplicate normalized relative path: {name!r}")
            seen.add(name)
            normalized.append((name, disk_path))

        normalized.sort(key=lambda entry: entry[0])
        resolved_include_tests = (
            any(PurePosixPath(name).name.startswith("test_") for name, _ in normalized)
            if include_tests is None
            else include_tests
        )

        files: list[SourceFile] = []
        manifest_rows: list[dict[str, object]] = []
        for relative, disk_path in normalized:
            payload = disk_path.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            source_file = SourceFile(relative, payload, digest)
            files.append(source_file)
            manifest_rows.append(
                {"path": source_file.path, "sha256": source_file.sha256, "bytes": source_file.byte_count}
            )
        return cls(
            project=project,
            files=tuple(files),
            source_fingerprint=manifest_fingerprint(manifest_rows),
            include_tests=resolved_include_tests,
            file_selection_policy=file_selection_policy,
            root_diagnostic=root_diagnostic,
        )

    @property
    def manifest(self) -> tuple[SourceManifestEntry, ...]:
        return tuple(
            {"path": item.path, "sha256": item.sha256, "bytes": item.byte_count}
            for item in self.files
        )

    def content_for(self, path: str) -> bytes | None:
        normalized = path.replace("\\", "/")
        for item in self.files:
            if item.path == normalized:
                return item.content
        return None


@dataclass(frozen=True)
class AnalyzerRequest:
    """Typed request passed to a static analyzer adapter."""

    snapshot: SourceSnapshot
    capabilities: tuple[str, ...]
    producer_config: Mapping[str, object] = field(default_factory=dict)
    execution_budget_seconds: float | None = None


class StaticAnalyzer(Protocol):
    """Port implemented by static-analyzer adapters (capture + offline normalize)."""

    analyzer: str

    def capture(self, request: AnalyzerRequest) -> AnalyzerArtifact: ...

    def normalize(self, artifact: AnalyzerArtifact, snapshot: SourceSnapshot) -> EvidenceBatch: ...


__all__ = [
    "AnalyzerRequest",
    "SourceManifestEntry",
    "SourceSnapshot",
    "StaticAnalyzer",
]
