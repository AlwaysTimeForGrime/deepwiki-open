"""Recorded, scripted, and live LSP client factory helpers."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ...helpers.lsp import RecordingLsp, ScriptedLsp
from ...ports.lsp import LspClient, LspConnector
from .stdio import Lsp


def _initialize_params(root: Path) -> dict[str, Any]:
    uri = root.as_uri()
    return {
        "processId": os.getpid(),
        "rootUri": uri,
        "capabilities": {
            "textDocument": {"callHierarchy": {"dynamicRegistration": False}}
        },
        "workspaceFolders": [{"uri": uri, "name": root.name}],
    }


def build_lsp_factory(
    root: Path,
    script_path: Path | str | None = None,
    *,
    connect: LspConnector | None = None,
) -> Callable[[], LspClient]:
    """Return a factory producing a fresh initialized LSP client per call."""

    def factory() -> LspClient:
        if script_path is not None:
            return ScriptedLsp(script_path)
        opener = connect if connect is not None else Lsp
        lsp = opener(root)
        try:
            lsp.request("initialize", _initialize_params(root))
            lsp.notify("initialized", {})
        except Exception:
            lsp.close()
            raise
        return lsp

    return factory


__all__ = ["RecordingLsp", "ScriptedLsp", "build_lsp_factory"]
