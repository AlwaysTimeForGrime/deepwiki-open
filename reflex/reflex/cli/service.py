"""Serve a laid-out Reflex snapshot on loopback. Viewport rendering stays client-side."""

import argparse
from collections.abc import Mapping
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
from typing import override
from urllib.parse import parse_qs, urlsplit

import relate

from ..adapters.relate.snapshot import read_snapshot
from ..adapters.relate.store import RelateStore
from ..adapters.snapshot_reader import SnapshotReader
from ..app.exploration.cypher import SnapshotCypher, encode_response, verified_connection
from ..app.exploration.service import QueryService
from ..ports.graph.store import GraphStore


class _QueryHTTPServer(HTTPServer):
    def __init__(self, port: int, service: QueryService) -> None:
        self.service = service
        super().__init__(("127.0.0.1", port), _Handler)


_LOOPBACK_ORIGIN_RE = re.compile(r"^http://(127\.0\.0\.1|localhost)(:\d+)?$")


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self) -> None:
        self._dispatch(post=False)

    def do_POST(self) -> None:
        self._dispatch(post=True)

    def do_OPTIONS(self) -> None:
        if not self._loopback_host_ok():
            self._write_json(403, {"error": "loopback host required"})
            return
        allowed, origin = self._resolve_cors_origin()
        if not allowed:
            self._write_json(403, {"error": "loopback origin required"})
            return
        self.send_response(204)
        self.send_header("Cache-Control", "no-store")
        if origin is not None:
            self._send_cors_headers(origin)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _loopback_host_ok(self) -> bool:
        server = self.server
        if not isinstance(server, _QueryHTTPServer):
            raise RuntimeError("query request handler needs a query server")
        port = server.server_port
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _resolve_cors_origin(self) -> tuple[bool, str | None]:
        origin = self.headers.get("Origin")
        if origin is None:
            return True, None
        if _LOOPBACK_ORIGIN_RE.match(origin) is None:
            return False, None
        return True, origin

    def _send_cors_headers(self, origin: str) -> None:
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _dispatch(self, *, post: bool) -> None:
        server = self.server
        if not isinstance(server, _QueryHTTPServer):
            raise RuntimeError("query request handler needs a query server")
        if not self._loopback_host_ok():
            self._write_json(403, {"error": "loopback host required"})
            return
        allowed, origin = self._resolve_cors_origin()
        if not allowed:
            self._write_json(403, {"error": "loopback origin required"})
            return
        try:
            url = urlsplit(self.path)
            params = parse_qs(url.query, keep_blank_values=True, max_num_fields=16)
        except ValueError:
            self._write_json(400, {"error": "malformed request"}, cors_origin=origin)
            return
        body = None
        if post:
            try:
                body = self._read_body()
            except (ValueError, TimeoutError, RecursionError) as error:
                self._write_json(400, {"error": str(error)}, cors_origin=origin)
                return
        try:
            status, response = server.service.handle(url.path, params, body)
        except Exception as error:
            self.log_error("query failed: %s", error)
            status, response = 500, {"error": "query failed"}
        self._write_json(status, response, cors_origin=origin)

    def _read_body(self) -> dict[str, object]:
        empty_lengths: list[str] = []
        lengths = self.headers.get_all("Content-Length", empty_lengths)
        if self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1:
            raise ValueError("one Content-Length header is required")
        raw = lengths[0].strip()
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 5 or int(raw) > 65536:
            raise ValueError("Content-Length must be at most 65536 bytes")
        length = int(raw)
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError("incomplete request body")
        body = json.loads(data, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
        if not isinstance(body, dict):
            raise ValueError("body must be a JSON object")
        return body

    def _write_json(
        self, status: int, body: Mapping[str, object], *, cors_origin: str | None = None
    ) -> None:
        data = encode_response(dict(body))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        if cors_origin is not None:
            self._send_cors_headers(cors_origin)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @override
    def version_string(self) -> str:
        return "Reflex"


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _invalid_constant(value: str) -> object:
    raise ValueError(f"invalid JSON constant {value}")


def main(argv: list[str] | None = None, *, graph_store: GraphStore | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--port", default=5300, type=int)
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    store = graph_store if graph_store is not None else RelateStore()
    with ExitStack() as resources:
        try:
            reference = store.reference_for_path(args.snapshot)
            cypher = None
            if isinstance(store, RelateStore):
                connection = resources.enter_context(verified_connection(reference))
                node_keys = {}
                graph = SnapshotReader(read_snapshot(connection, node_keys=node_keys))
                edge_rows = connection.execute(
                    "MATCH (a)-[r]->(b) RETURN elementId(r) AS id, type(r) AS kind, "
                    "elementId(a) AS s, elementId(b) AS t"
                )
                cypher = SnapshotCypher.from_connection(connection, node_keys, edge_rows)
            else:
                graph = store.open(reference)
            service = QueryService(graph, reference.artifact_id, cypher)
            server = resources.enter_context(_QueryHTTPServer(args.port, service))
        except (ValueError, OSError, relate.Error) as error:
            parser.error(str(error))
        print(f"Reflex service at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main"]
