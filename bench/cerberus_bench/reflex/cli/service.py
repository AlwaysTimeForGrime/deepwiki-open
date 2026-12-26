"""Serve a laid-out Reflex snapshot on loopback. Viewport rendering stays client-side."""

import argparse
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from typing import override
from urllib.parse import parse_qs, urlsplit

from ..adapters.relate.store import RelateStore
from ..app.exploration.service import QueryService
from ..ports.graph.store import GraphStore


class _QueryHTTPServer(HTTPServer):
    def __init__(self, port: int, service: QueryService) -> None:
        self.service = service
        super().__init__(("127.0.0.1", port), _Handler)


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self) -> None:
        server = self.server
        if not isinstance(server, _QueryHTTPServer):
            raise RuntimeError("query request handler needs a query server")
        port = server.server_port
        if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self._write_json(403, {"error": "loopback host required"})
            return
        try:
            url = urlsplit(self.path)
            params = parse_qs(url.query, keep_blank_values=True, max_num_fields=16)
        except ValueError:
            self._write_json(400, {"error": "malformed request"})
            return
        try:
            status, body = server.service.handle(url.path, params)
        except Exception as error:
            self.log_error("query failed: %s", error)
            status, body = 500, {"error": "query failed"}
        self._write_json(status, body)

    def _write_json(self, status: int, body: Mapping[str, object]) -> None:
        data = json.dumps(dict(body), ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @override
    def version_string(self) -> str:
        return "Reflex"


def main(argv: list[str] | None = None, *, graph_store: GraphStore | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--port", default=5300, type=int)
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    store = graph_store if graph_store is not None else RelateStore()
    try:
        reference = store.reference_for_path(args.snapshot)
        service = QueryService(store.open(reference), reference.artifact_id)
        server = _QueryHTTPServer(args.port, service)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    with server:
        print(f"Reflex service at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


__all__ = ["main"]
