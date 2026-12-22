"""Recorded LSP call-hierarchy sessions for the graph-view pilot.

``ScriptedLsp`` replays a JSON capture so tests and repeat runs need no
``pyrefly lsp`` subprocess; ``RecordingLsp`` wraps a live client and dumps
the same shape. Script format::

    {
      "functions": {
        "<abs path>:<def line, 1-based>": {
          "prepare": [ <prepareCallHierarchy items> ],
          "calls":   { "<item name>": [ <outgoingCalls results> ] },
          "error":   "<message>"            // optional: raise on prepare
        }
      }
    }

``calls`` may also be a bare list, applied to every prepared item.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .external import uri_to_path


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
            if spec.get("error"):
                raise RuntimeError(spec["error"])
            self._pending = spec
            return spec.get("prepare") or []
        if method == "callHierarchy/outgoingCalls":
            spec = self._pending or {}
            calls = spec.get("calls") or {}
            if isinstance(calls, list):
                return calls
            item = params.get("item") or {}
            return calls.get(item.get("name"), [])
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
        result = self.inner.request(method, params)
        if method == "textDocument/prepareCallHierarchy":
            key = _fn_key(params["textDocument"]["uri"], params["position"])
            self._pending_key = key
            spec = self.functions.setdefault(key, {})
            spec["prepare"] = result or []
            spec.setdefault("calls", {})
        elif method == "callHierarchy/outgoingCalls" and self._pending_key:
            item = params.get("item") or {}
            name = item.get("name") or "item"
            spec = self.functions.setdefault(self._pending_key, {})
            calls = spec.setdefault("calls", {})
            if isinstance(calls, dict):
                calls.setdefault(name, []).extend(result or [])
        return result

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.inner.notify(method, params)

    def close(self) -> None:
        self.inner.close()

    def script(self) -> dict[str, Any]:
        return {"functions": self.functions}
