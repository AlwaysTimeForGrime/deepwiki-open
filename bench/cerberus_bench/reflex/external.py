"""Harvest call-hierarchy data from one long-lived `pyrefly lsp` session.

Writes ExternalFunction nodes and CALLS_EXTERNAL edges for callees that have no
in-repo definition, which the SCIP/AST writer drops by construction.

    python lsp_calls.py --limit 20 --write
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import threading
from pathlib import Path

from neo4j import GraphDatabase

from .paths import REPO

REPO_URI = REPO.as_uri()


def uri_to_path(uri: str) -> Path | None:
    if not uri.startswith("file:///"):
        return None
    from urllib.parse import unquote, urlparse

    return Path(unquote(urlparse(uri).path.lstrip("/")))


class Lsp:
    def __init__(self, cwd: Path) -> None:
        self.proc = subprocess.Popen(
            ["pyrefly", "lsp"],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.next_id = 0
        threading.Thread(target=self._drain_err, daemon=True).start()

    def _drain_err(self) -> None:
        # pyrefly: ignore[not-iterable]
        for _ in self.proc.stderr:
            pass

    # pyrefly: ignore[implicit-any-type-argument]
    def _write(self, payload: dict) -> None:
        body = json.dumps(payload).encode()
        # pyrefly: ignore[missing-attribute]
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        # pyrefly: ignore[missing-attribute]
        self.proc.stdin.flush()

    # pyrefly: ignore[implicit-any-type-argument]
    def _read(self) -> dict:
        length = None
        while True:
            # pyrefly: ignore[missing-attribute]
            line = self.proc.stdout.readline()
            if not line:
                raise EOFError("lsp closed")
            line = line.strip()
            if not line:
                break
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":")[1])
        # pyrefly: ignore[missing-attribute]
        return json.loads(self.proc.stdout.read(length))

    # pyrefly: ignore[implicit-any-type-argument]
    def request(self, method: str, params: dict):
        self.next_id += 1
        rid = self.next_id
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            msg = self._read()
            if "method" in msg and "id" in msg:
                # Server->client request (e.g. workspace/configuration). Answer
                # with null — leaving it hanging can stall the server.
                self._write({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result")

    # pyrefly: ignore[implicit-any-type-argument]
    def notify(self, method: str, params: dict) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def close(self) -> None:
        try:
            # pyrefly: ignore[bad-argument-type]
            self.request("shutdown", None)
            self.notify("exit", {})
        except Exception:  # noqa: BLE001, S110 - LSP may already be dead; shutdown is best effort
            pass
        self.proc.terminate()


def is_external(target: Path, project: Path) -> bool:
    """site-packages and bundled stubs live under the project root on uv."""
    posix = target.as_posix()
    if any(marker in posix for marker in (".venv", "site-packages", "pyrefly_bundled")):
        return True
    return not (target == project or project in target.parents)


def name_column(source_line: str, name: str) -> int:
    """Column of the function name in its ``def`` line.

    The first bare occurrence of the name can be a comment, decorator argument
    or default value; the definition site is ``def [async] name(``.
    """
    match = re.search(rf"\bdef\s+(?:async\s+)?{re.escape(name)}\s*\(", source_line)
    if match:
        return match.start() + match.group(0).index(name)
    match = re.search(re.escape(name), source_line)
    return match.start() if match else source_line.find("(") + 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--write", action="store_true")
    ap.add_argument(
        "--root", default=".", help="project root with its own pyproject/venv"
    )
    args = ap.parse_args()
    project = REPO / args.root
    project_uri = project.as_uri()

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        funcs = [
            dict(r)
            for r in s.run(
                """
            MATCH (f:Function) WHERE f.path STARTS WITH $prefix
            RETURN f.path AS path, f.line_number AS line, f.name AS name
            ORDER BY f.path, f.line_number
        """,
                prefix=project.as_posix() + "/",
            )
        ]
    if args.limit:
        funcs = funcs[: args.limit]

    lsp = Lsp(project)
    lsp.request(
        "initialize",
        {
            "processId": os.getpid(),
            "rootUri": project_uri,
            "capabilities": {
                "textDocument": {"callHierarchy": {"dynamicRegistration": False}}
            },
            "workspaceFolders": [{"uri": project_uri, "name": project.name}],
        },
    )
    lsp.notify("initialized", {})

    sources = {}
    opened = set()
    external = {}
    edges = []
    failed = 0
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
                        continue  # in-repo calls already have CALLS edges
                    detail = to.get("detail") or to["name"]
                    external[detail] = {
                        "name": to["name"],
                        "detail": detail,
                        "uri": to["uri"],
                    }
                    for rng in call.get("fromRanges", []):
                        edges.append(
                            {
                                "path": fn["path"],
                                "line": fn["line"],
                                "detail": detail,
                                "call_line": rng["start"]["line"] + 1,
                            }
                        )
        except Exception:  # noqa: BLE001 - LSP may already be dead; shutdown is best effort
            failed += 1
        if n % 100 == 0:
            print(
                f"  {n}/{len(funcs)} functions, {len(external)} external symbols",
                flush=True,
            )

    lsp.close()
    print(
        f"functions {len(funcs)}  failed {failed}  external symbols {len(external)}  call sites {len(edges)}"
    )
    if not args.write:
        driver.close()
        return 0

    with driver.session(database="neo4j") as s:
        for i in range(0, len(external), 500):
            s.run(
                """
                UNWIND $rows AS row
                MERGE (e:ExternalFunction {qualified_name: row.detail})
                SET e.name = row.name, e.uri = row.uri,
                    e.module = coalesce(row.detail, ''), e.lang = 'python'
            """,
                rows=list(external.values())[i : i + 500],
            ).consume()
        written = 0
        for i in range(0, len(edges), 500):
            # pyrefly: ignore[unsupported-operation]
            written += s.run(
                """
                UNWIND $rows AS row
                MATCH (f:Function {path: row.path, line_number: row.line})
                MATCH (e:ExternalFunction {qualified_name: row.detail})
                MERGE (f)-[r:CALLS_EXTERNAL {line_number: row.call_line}]->(e)
                SET r.source = 'pyrefly-lsp-call-hierarchy'
                RETURN count(r) AS n
            """,
                rows=edges[i : i + 500],
            ).single()["n"]
        print("external nodes:", len(external), " edges:", written)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
