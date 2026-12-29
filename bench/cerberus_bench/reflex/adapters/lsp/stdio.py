"""Live stdio ``pyrefly lsp`` client adapter."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any


class Lsp:
    """Minimal synchronous LSP client over stdio."""

    def __init__(self, cwd: Path) -> None:
        self.proc = subprocess.Popen(
            ["pyrefly", "lsp"],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.next_id = 0
        self._stderr_thread = threading.Thread(target=self._drain_err, daemon=True)
        self._stderr_thread.start()

    def _drain_err(self) -> None:
        if self.proc.stderr is None:
            return
        for _ in self.proc.stderr:
            pass

    def _write(self, payload: dict[str, Any]) -> None:
        if self.proc.stdin is None:
            raise RuntimeError("lsp stdin is closed")
        body = json.dumps(payload).encode()
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def _read(self) -> dict[str, Any]:
        if self.proc.stdout is None:
            raise RuntimeError("lsp stdout is closed")
        length: int | None = None
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise EOFError("lsp closed")
            line = line.strip()
            if not line:
                break
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":")[1])
        if length is None:
            raise ValueError("missing Content-Length header from lsp")
        return json.loads(self.proc.stdout.read(length))

    def request(self, method: str, params: dict[str, Any]) -> Any:
        self.next_id += 1
        rid = self.next_id
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            msg = self._read()
            if "method" in msg and "id" in msg:
                self._write({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result")

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def close(self) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        finally:
            self._stderr_thread.join()
            if self.proc.stdout is not None:
                self.proc.stdout.close()
            if self.proc.stderr is not None:
                self.proc.stderr.close()


__all__ = ["Lsp"]
