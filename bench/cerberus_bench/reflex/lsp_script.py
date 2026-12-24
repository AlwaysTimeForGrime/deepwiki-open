"""Recorded LSP call-hierarchy sessions for the graph-view pilot.

``ScriptedLsp`` replays a JSON capture so tests and repeat runs need no
``pyrefly lsp`` subprocess; ``RecordingLsp`` wraps a live client and dumps
the same shape. Script format::

    {
      "functions": {
        "<abs path>:<def line, 1-based>": {
          "prepare": [ <prepareCallHierarchy items> ],
          "calls":   { "<item name>": [ <outgoingCalls results> ] },
          "outgoing_errors": { "<item name>": "<message>" },
          "error":   "<message>"            // optional: raise on prepare
        }
      }
    }

``calls`` may also be a bare list, applied to every prepared item.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .external import uri_to_path
from .ports.lsp import LspClient, LspConnector


def _fn_key(uri: str, position: dict[str, Any]) -> str:
    path = uri_to_path(uri)
    return f"{path}:{position['line'] + 1}"


class ScriptedLsp:
    """Replays recorded ``prepareCallHierarchy``/``outgoingCalls`` responses."""

    def __init__(self, script_path: Path | str) -> None:
        data = json.loads(Path(script_path).read_text(encoding="utf-8"))
        self.functions: dict[str, dict[str, Any]] = data.get("functions", {})
        self.notifications: list[dict[str, Any]] = []
        self._pending: dict[str, Any] | None = None

    def request(self, method: str, params: dict[str, Any]) -> Any:
        if method == "initialize":
            caps: dict[str, Any] = {}
            return {"capabilities": caps}
        if method == "shutdown":
            return None
        if method == "textDocument/prepareCallHierarchy":
            key = _fn_key(params["textDocument"]["uri"], params["position"])
            spec = self.functions.get(key, {})
            self._pending = spec
            if spec.get("error"):
                raise RuntimeError(spec["error"])
            return spec.get("prepare") or []
        if method == "callHierarchy/outgoingCalls":
            spec = self._pending or {}
            item = params.get("item") or {}
            name = item.get("name") or "item"
            errors = spec.get("outgoing_errors") or {}
            if name in errors:
                raise RuntimeError(errors[name])
            calls = spec.get("calls") or {}
            if isinstance(calls, list):
                return calls
            return calls.get(name, [])
        return None

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.notifications.append({"method": method, "params": params})

    def close(self) -> None:
        pass


class RecordingLsp:
    """Wraps a live LSP client and records responses in script shape."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.functions: dict[str, dict[str, Any]] = {}
        self._pending_key: str | None = None

    def request(self, method: str, params: dict[str, Any]) -> Any:
        if method == "textDocument/prepareCallHierarchy":
            key = _fn_key(params["textDocument"]["uri"], params["position"])
            self._pending_key = key
            spec: dict[str, Any] = {}
            self.functions[key] = spec
            try:
                result = self.inner.request(method, params)
            except Exception as exc:
                spec["error"] = str(exc) or type(exc).__name__
                raise
            spec["prepare"] = result or []
            return result
        if method == "callHierarchy/outgoingCalls" and self._pending_key is not None:
            item = params.get("item") or {}
            name = item.get("name") or "item"
            spec = self.functions[self._pending_key]
            try:
                result = self.inner.request(method, params)
            except Exception as exc:
                spec.setdefault("outgoing_errors", {})[name] = str(exc) or type(exc).__name__
                raise
            calls = spec.setdefault("calls", {})
            calls.setdefault(name, []).extend(result or [])
            return result
        return self.inner.request(method, params)

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.inner.notify(method, params)

    def close(self) -> None:
        self.inner.close()

    def script(self) -> dict[str, Any]:
        return {"functions": self.functions}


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
    """Return a factory producing a fresh initialized LSP client per call.

    ``script_path`` replays a recorded session; otherwise a live
    ``pyrefly lsp`` client is connected (injectable via ``connect``) and
    initialized with the call-hierarchy handshake. A failed handshake
    closes the client before propagating.
    """

    def factory() -> LspClient:
        if script_path is not None:
            return ScriptedLsp(script_path)
        opener = connect
        if opener is None:
            from .external import Lsp

            opener = Lsp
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
