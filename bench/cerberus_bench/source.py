"""Source loading and citation validation."""

from __future__ import annotations

from pathlib import Path

from .models import SourceFile

LANGUAGE_BY_SUFFIX = {
    ".rs": "rust",
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".java": "java",
    ".rb": "ruby",
    ".cs": "csharp",
}


class SourceLoader:
    def __init__(self, repository: str | Path) -> None:
        self.repository = Path(repository).resolve()

    def load(self, path: str | Path, *, language: str | None = None) -> SourceFile:
        absolute = (self.repository / path).resolve()
        try:
            relative = absolute.relative_to(self.repository).as_posix()
        except ValueError as exc:
            raise ValueError(f"source path is outside repository: {path}") from exc

        text = absolute.read_text(encoding="utf-8", errors="replace")
        inferred_language = language or _language_for(absolute)
        return SourceFile(
            path=relative,
            text=text,
            line_count=len(text.splitlines()),
            language=inferred_language,
            repository=str(self.repository),
        )

    def line_count(self, path: str | Path) -> int:
        return self.load(path).line_count


def validate_citation(loader: SourceLoader, file: str, start_line: int, end_line: int) -> bool:
    if start_line < 1 or end_line < start_line:
        return False
    try:
        source = loader.load(file)
    except (OSError, ValueError):
        return False
    return end_line <= source.line_count


def _language_for(path: Path) -> str:
    return LANGUAGE_BY_SUFFIX.get(path.suffix.lower(), "unknown")
