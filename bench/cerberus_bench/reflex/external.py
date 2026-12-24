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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import REPO

REPO_URI = REPO.as_uri()

# ``source`` is part of the merge identity: the SCIP writer observes the same
# call sites, and without it in the key this edge's provenance would be
# overwritten — and a source-scoped delete would remove the only copy.
LSP_CALL_MERGE = """
UNWIND $rows AS row
MATCH (f:Function {path: row.path, line_number: row.line})
MATCH (e:ExternalFunction {qualified_name: row.detail})
MERGE (f)-[r:CALLS_EXTERNAL {line_number: row.call_line,
                             call_col: row.call_col,
                             source: 'pyrefly-lsp-call-hierarchy'}]->(e)
RETURN count(r) AS n
"""


def uri_to_path(uri: str) -> Path | None:
    """Convert a ``file://`` URI to a local filesystem path.

    Args:
        uri: URI string, typically from an LSP document or symbol.

    Returns:
        The decoded filesystem path, or ``None`` for non-file URIs.
    """
    if not uri.startswith("file:///"):
        return None
    from urllib.parse import unquote, urlparse

    return Path(unquote(urlparse(uri).path.lstrip("/")))


class Lsp:
    """Minimal synchronous LSP client over stdio.

    Spawns one ``pyrefly lsp`` process and speaks JSON-RPC over
    Content-Length-framed stdin/stdout. Server-to-client requests are
    answered with null results so the server never stalls.
    """

    def __init__(self, cwd: Path) -> None:
        """Start the ``pyrefly lsp`` subprocess rooted at ``cwd``.

        Args:
            cwd: Project root used as the server's working directory.
        """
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
        """Discard server stderr so the pipe never fills and blocks the server."""
        if self.proc.stderr is None:
            return
        for _ in self.proc.stderr:
            pass

    # pyrefly: ignore[implicit-any-type-argument]
    def _write(self, payload: dict) -> None:
        """Send one JSON-RPC message framed with a Content-Length header."""
        if self.proc.stdin is None:
            raise RuntimeError("lsp stdin is closed")
        body = json.dumps(payload).encode()
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    # pyrefly: ignore[implicit-any-type-argument]
    def _read(self) -> dict:
        """Read one framed JSON-RPC message from the server.

        Returns:
            The parsed JSON-RPC message object.
        """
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

    # pyrefly: ignore[implicit-any-type-argument]
    def request(self, method: str, params: dict):
        """Send a JSON-RPC request and block until its response arrives.

        Interleaved server-to-client requests are answered with ``null``.

        Args:
            method: LSP method name (e.g. ``callHierarchy/outgoingCalls``).
            params: Method parameters object.

        Returns:
            The ``result`` field of the matching response, or ``None``.
        """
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
        """Send a JSON-RPC notification (no response expected)."""
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def close(self) -> None:
        """Release this worker even if the server stops responding."""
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


def is_external(target: Path, project: Path) -> bool:
    """Decide whether a resolved callee path lies outside the project.

    site-packages and bundled stubs live under the project root on uv, so
    path containment alone is not sufficient.

    Args:
        target: Resolved filesystem path of the callee definition.
        project: Project root path.

    Returns:
        ``True`` when the target is a dependency or otherwise external.
    """
    posix = target.as_posix()
    if any(marker in posix for marker in (".venv", "site-packages", "pyrefly_bundled")):
        return True
    return not (target == project or project in target.parents)


LSP_CALL_SOURCE = "pyrefly-lsp-call-hierarchy"

# Authoritative refresh: delete this source's edges for exactly the callers
# whose lookup completed this run, then replace. A failed lookup or a
# function skipped by --limit keeps its previous edges, and a successful
# empty response clears them. SCIP-owned edges carry a different source and
# are untouched.
DELETE_LSP_EDGES = """
UNWIND $rows AS row
MATCH (f:Function {path: row.path, line_number: row.line})
      -[r:CALLS_EXTERNAL]->()
WHERE r.source = 'pyrefly-lsp-call-hierarchy'
DELETE r
"""

UPSERT_EXTERNAL_NODES = """
UNWIND $rows AS row
MERGE (e:ExternalFunction {qualified_name: row.detail})
SET e.name = row.name, e.uri = row.uri,
    e.module = coalesce(row.detail, ''), e.lang = 'python'
"""


@dataclass
class Harvest:
    """Result of one LSP call-hierarchy pass over a function set.

    ``external`` maps qualified name -> node row, ``edges`` the call-site
    rows, ``queried`` the callers whose lookup completed (their LSP edges
    are authoritative this run), ``failed`` the count of lookups that
    raised and ``failed_funcs`` their identities — failed callers are
    incomplete evidence, not empty results.
    """

    external: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: list[dict[str, Any]] = field(default_factory=list)
    queried: list[dict[str, Any]] = field(default_factory=list)
    failed: int = 0
    failed_funcs: list[dict[str, Any]] = field(default_factory=list)


def harvest(lsp: Any, funcs: list[dict[str, Any]], project: Path) -> Harvest:
    """Query one LSP session for outgoing calls of each function.

    Pure with respect to the graph: takes any object with the ``Lsp``
    request/notify surface (the real client or a recorded adapter) and
    returns the harvest. File IO is limited to reading caller sources for
    ``name_column``.
    """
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
        # Edges buffer per function: a failed or partial lookup must neither
        # refresh nor delete that function's existing LSP edges.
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
                        continue  # in-repo calls already have CALLS edges
                    # LSP details use '#' between class and member
                    # (click.core.Group#group); external_scip canonicalizes
                    # to '.', so normalize here or the two writers fork the
                    # same symbol into duplicate ExternalFunction nodes.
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
            # Only a complete, successful response makes this function's LSP
            # edges authoritative — including the empty case, which clears
            # whatever the function previously called.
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


def write_external(tx: Any, result: Harvest) -> int:
    """Apply a harvest inside one write transaction.

    Deletes this source's edges for exactly the queried callers, upserts
    the ExternalFunction nodes, then merges the call-site edges. All of it
    commits or rolls back together.
    """
    tx.run(DELETE_LSP_EDGES, rows=result.queried).consume()
    for i in range(0, len(result.external), 500):
        tx.run(
            UPSERT_EXTERNAL_NODES,
            rows=list(result.external.values())[i : i + 500],
        ).consume()
    written = 0
    for i in range(0, len(result.edges), 500):
        # pyrefly: ignore[unsupported-operation]
        written += tx.run(
            LSP_CALL_MERGE,
            rows=result.edges[i : i + 500],
        ).single()["n"]
    return written


def name_column(source_line: str, name: str) -> int:
    """Column of the function name in its ``def`` line.

    The first bare occurrence of the name can be a comment, decorator argument
    or default value; the definition site is ``def [async] name(``.

    Args:
        source_line: Text of the source line containing the definition.
        name: Function name to locate.

    Returns:
        Zero-based column index of the name within the line.
    """
    match = re.search(rf"\bdef\s+(?:async\s+)?{re.escape(name)}\s*\(", source_line)
    if match:
        return match.start() + match.group(0).index(name)
    match = re.search(re.escape(name), source_line)
    return match.start() if match else source_line.find("(") + 1


def main() -> int:
    """Harvest external call sites and optionally persist them to Neo4j.

    Queries Neo4j for all Function nodes under ``--root``, asks pyrefly's LSP
    for each function's outgoing call hierarchy, and records callees that
    resolve outside the project as ExternalFunction nodes with
    CALLS_EXTERNAL edges.

    Returns:
        Process exit code (``0`` on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--write", action="store_true")
    ap.add_argument(
        "--root", default=".", help="project root with its own pyproject/venv"
    )
    ap.add_argument(
        "--db",
        type=Path,
        help="embedded relate .rl target; default is the NEO4J_* driver",
    )
    args = ap.parse_args()
    project = REPO / args.root
    project_uri = project.as_uri()

    if args.db:
        from ._neo4j import connect_relate

        driver = connect_relate(args.db)
    else:
        from neo4j import GraphDatabase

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

    result = harvest(lsp, funcs, project)
    lsp.close()
    print(
        f"functions {len(funcs)}  failed {result.failed}  external symbols {len(result.external)}  call sites {len(result.edges)}"
    )
    if not args.write:
        driver.close()
        return 0

    with driver.session(database="neo4j") as s:
        written = s.execute_write(lambda tx: write_external(tx, result))
        print("external nodes:", len(result.external), " edges:", written)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
