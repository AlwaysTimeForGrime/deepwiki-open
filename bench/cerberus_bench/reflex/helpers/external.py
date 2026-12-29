"""Pure LSP call-hierarchy harvest helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from ..ports.lsp import LspClient
from .paths import REPO

REPO_URI = REPO.as_uri()
LSP_CALL_SOURCE = "pyrefly-lsp-call-hierarchy"


def uri_to_path(uri: str) -> Path | None:
    """Convert a ``file://`` URI to a local filesystem path."""
    if not uri.startswith("file:///"):
        return None
    return Path(unquote(urlparse(uri).path.lstrip("/")))


def is_external(target: Path, project: Path) -> bool:
    """Decide whether a resolved callee path lies outside the project."""
    posix = target.as_posix()
    if any(marker in posix for marker in (".venv", "site-packages", "pyrefly_bundled")):
        return True
    return not (target == project or project in target.parents)


@dataclass
class Harvest:
    """Result of one LSP call-hierarchy pass over a function set."""

    external: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: list[dict[str, Any]] = field(default_factory=list)
    queried: list[dict[str, Any]] = field(default_factory=list)
    failed: int = 0
    failed_funcs: list[dict[str, Any]] = field(default_factory=list)


def name_column(source_line: str, name: str) -> int:
    """Zero-based column of the function name in its ``def`` line."""
    match = re.search(rf"\bdef\s+(?:async\s+)?{re.escape(name)}\s*\(", source_line)
    if match:
        return match.start() + match.group(0).index(name)
    match = re.search(re.escape(name), source_line)
    return match.start() if match else source_line.find("(") + 1


def harvest(lsp: LspClient, funcs: list[dict[str, Any]], project: Path) -> Harvest:
    """Query one LSP session for outgoing calls of each function."""
    sources: dict[Path, list[str]] = {}
    opened: set[Path] = set()
    out = Harvest()
    for n, fn in enumerate(funcs, 1):
        path = Path(fn["path"])
        if path not in sources:
            try:
                sources[path] = path.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines()
            except OSError:
                sources[path] = []
        lines = sources[path]
        if fn["line"] - 1 >= len(lines):
            continue
        if path not in opened:
            lsp.notify(
                "textDocument/didOpen",
                {
                    "textDocument": {
                        "uri": path.as_uri(),
                        "languageId": "python",
                        "version": 1,
                        "text": "\n".join(lines),
                    }
                },
            )
            opened.add(path)
        column = name_column(lines[fn["line"] - 1], fn["name"])
        fn_edges = []
        fn_external = {}
        try:
            items = (
                lsp.request(
                    "textDocument/prepareCallHierarchy",
                    {
                        "textDocument": {"uri": path.as_uri()},
                        "position": {"line": fn["line"] - 1, "character": column},
                    },
                )
                or []
            )
            for item in items:
                for call in (
                    lsp.request("callHierarchy/outgoingCalls", {"item": item}) or []
                ):
                    to = call["to"]
                    target = uri_to_path(to["uri"])
                    if target is not None and not is_external(target, project):
                        continue
                    detail = (to.get("detail") or to["name"]).replace("#", ".")
                    fn_external[detail] = {
                        "name": to["name"],
                        "detail": detail,
                        "uri": to["uri"],
                    }
                    for rng in call.get("fromRanges", []):
                        fn_edges.append(
                            {
                                "path": fn["path"],
                                "line": fn["line"],
                                "detail": detail,
                                "call_line": rng["start"]["line"] + 1,
                                "call_col": rng["start"].get("character"),
                            }
                        )
            out.queried.append({"path": fn["path"], "line": fn["line"]})
            out.external.update(fn_external)
            out.edges.extend(fn_edges)
        except Exception:  # noqa: BLE001 - LSP may already be dead; shutdown is best effort
            out.failed += 1
            out.failed_funcs.append({"path": fn["path"], "line": fn["line"]})
        if n % 100 == 0:
            print(
                f"  {n}/{len(funcs)} functions, {len(out.external)} external symbols",
                flush=True,
            )
    return out


__all__ = [
    "LSP_CALL_SOURCE",
    "REPO_URI",
    "Harvest",
    "harvest",
    "is_external",
    "name_column",
    "uri_to_path",
]
