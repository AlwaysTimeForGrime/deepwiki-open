"""LSP client port for call-hierarchy queries."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol


class LspClient(Protocol):
    """Minimal synchronous LSP surface used by call-hierarchy harvest."""

    def request(self, method: str, params: dict[str, Any]) -> Any: ...

    def notify(self, method: str, params: dict[str, Any]) -> None: ...

    def close(self) -> None: ...


LspConnector = Callable[[Path], LspClient]

__all__ = ["LspClient", "LspConnector"]
