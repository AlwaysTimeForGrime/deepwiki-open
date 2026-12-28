"""Fill signatures/docstrings, then build chunk context and contextual text.

Everything comes from the graph (CHUNK_OF, CONTAINS, CALLS) except the
signature and docstring, which come from the AST that produced the nodes.

    python chunk_context.py --root bench --siblings 1 --write
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Mapping
import os
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .helpers.sources import collect_signatures, signature_of  # noqa: F401
from .paths import REPO

type ChunkRecord = dict[str, Any]
type LinkedFunction = dict[str, Any]
type ClassRecord = dict[str, Any]


def _load_chunks(session: Any, root: Path) -> dict[str, ChunkRecord]:
    # Index chunks by "path#chunk_index" for fast lookup while linking.
    # Scoped to --root: context is per-root state, and a peer root's
    # chunks must not be read or rewritten by this run.
    rows = session.run(
        """
        MATCH (c:Chunk) WHERE c.path STARTS WITH $root
        RETURN c.path + '#' + toString(c.chunk_index) AS key,
                c.path AS path, c.chunk_index AS idx, c.start_line AS start,
                c.end_line AS end, c.relative_path AS rel, c.text AS text
        """,
        root=root.as_posix().rstrip("/") + "/",
    )
    chunks: dict[str, ChunkRecord] = {}
    for r in rows:
        chunks[str(r["key"])] = dict(r)
    return chunks


def _load_linked_functions(session: Any) -> dict[str, list[LinkedFunction]]:
    # Map each chunk to the functions it contains or is nested under.
    linked: dict[str, list[LinkedFunction]] = defaultdict(list)
    for r in session.run("""
        MATCH (c:Chunk)-[:CHUNK_OF]->(f:Function)
        RETURN c.path + '#' + toString(c.chunk_index) AS key,
        f.name AS name, f.line_number AS line, f.signature AS sig
    """):
        linked[str(r["key"])].append(
            {"name": r["name"], "line": r["line"], "sig": r["sig"]}
        )
    for items in linked.values():
        items.sort(key=lambda f: (f["line"], f["name"]))
    return linked


def _load_classes(session: Any) -> dict[str, list[ClassRecord]]:
    # Group class definitions by file so enclosing classes can be found.
    classes: dict[str, list[ClassRecord]] = defaultdict(list)
    for r in session.run(
        "MATCH (k:Class) RETURN k.path AS path, k.name AS name, "
        "k.line_number AS line, k.end_line AS end"
    ):
        classes[str(r["path"])].append(dict(r))
    return classes


def _load_callees(session: Any) -> dict[tuple[str, int], list[str]]:
    # Collect non-dunder callee names per function, keyed by
    # (path, line_number) to match the Function node identity.
    dunder_suffixes = (
        ".__init__",
        ".__new__",
        ".__call__",
        ".__enter__",
        ".__exit__",
        ".__repr__",
        ".__eq__",
        ".__hash__",
    )
    callees: dict[tuple[str, int], list[str]] = defaultdict(list)
    for query in (
        """
        MATCH (f:Function)-[:CALLS]->(u:Function)
        RETURN f.path AS path, f.line_number AS line, u.name AS name
        """,
        """
        MATCH (f:Function)-[:CALLS_EXTERNAL]->(e:ExternalFunction)
        RETURN f.path AS path, f.line_number AS line, e.qualified_name AS name
        """,
    ):
        for r in session.run(query):
            name = str(r["name"])
            if not name.endswith(dunder_suffixes):
                callees[(str(r["path"]), int(r["line"]))].append(name)
    # Deterministic order before dedup/truncation: database return order
    # is unspecified, so identical graph facts could otherwise produce
    # different `uses` sets — and different embedding payloads.
    for names in callees.values():
        names.sort()
    return callees


def _compute_chunk_updates(
    chunks: Mapping[str, ChunkRecord],
    linked: Mapping[str, list[LinkedFunction]],
    classes: Mapping[str, list[ClassRecord]],
    callees: Mapping[tuple[str, int], list[str]],
    siblings: int,
) -> list[dict[str, Any]]:
    updates: list[dict[str, Any]] = []
    by_path: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for key, c in chunks.items():
        by_path[str(c["path"])].append((int(c["idx"]), key))

    for path, path_items in by_path.items():
        path_items.sort()
        file_classes = classes.get(path, [])
        for pos, (idx, key) in enumerate(path_items):
            c = chunks[key]
            start = c["start"]
            end = c["end"]
            fns = linked.get(key, [])
            # Functions whose body falls inside this chunk's line range.
            defines = [f for f in fns if start <= f["line"] <= end]
            # Functions that merely enclose the chunk (outer scopes).
            outer = [f for f in fns if f["line"] < start]
            outer.sort(key=lambda f: f["line"])

            # Classes whose line span fully contains this chunk.
            cls = [
                k
                for k in file_classes
                if k["line"] <= start and k["end"] >= end
            ]
            cls.sort(key=lambda k: k["line"])

            # Compose a dotted-ish scope label, e.g. "Class > outer_func".
            scope = ""
            if cls:
                scope = str(cls[-1]["name"])
                if outer:
                    scope += " > " + str(outer[-1]["name"])
            elif outer:
                scope = str(outer[-1]["name"])

            # Names defined by this chunk and names it calls (deduped).
            defined = [f["name"] for f in defines]
            uses: list[str] = []
            for f in defines:
                for name in callees.get((path, int(f["line"])), []):
                    if name not in defined and name not in uses:
                        uses.append(name)

            # "Before" is the text before this chunk in the file, "after" is what
            # follows it. These were the wrong way round, so every context line
            # named the neighbours under the opposite heading.
            before: list[str] = []
            for _, neighbor_key in path_items[max(0, pos - siblings) : pos]:
                before.extend(str(f["name"]) for f in linked.get(neighbor_key, []))
            after: list[str] = []
            for _, neighbor_key in path_items[pos + 1 : pos + 1 + siblings]:
                after.extend(str(f["name"]) for f in linked.get(neighbor_key, []))

            # Prefer full signatures for the "Defines" line, falling back to
            # bare names when no signature was collected.
            signature_text = [str(f["sig"] or f["name"]) for f in defines]
            # Assemble the human-readable context header.
            context = "# " + str(c["rel"])
            if scope:
                context += "\n# Scope: " + scope
            if signature_text:
                context += "\n# Defines: " + ", ".join(signature_text)
            if uses:
                context += "\n# Uses: " + ", ".join(uses[:10])
            if after:
                context += "\n# After: " + ", ".join(after)
            if before:
                context += "\n# Before: " + ", ".join(before)

            updates.append(
                {
                    "key": key,
                    "path": path,
                    "idx": idx,
                    "context": context,
                    "defines": signature_text,
                    "uses": uses[:10],
                    "scope": scope,
                    "after": after,
                    "before": before,
                    # The chunk text prefixed by its context header, for
                    # downstream embedding/retrieval use.
                    "contextual_text": context + "\n\n" + str(c["text"] or ""),
                }
            )
    return updates


def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    """Parse CLI args, enrich Function nodes, and write chunk context.

    With ``--write``, signatures/docstrings are persisted to matching
    ``Function`` nodes and the computed context fields are written back to
    each ``Chunk`` node. Without it, everything is computed and reported
    but not persisted.

    Returns:
        Process exit code (``0`` on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--siblings", type=int, default=1)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    root = REPO / args.root

    driver = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        sigs = collect_signatures(root)
        if args.write:
            # Batch signature updates so each UNWIND stays reasonably sized.
            for i in range(0, len(sigs), 1000):
                s.run(
                    """
                    UNWIND $rows AS row
                    MATCH (f:Function {path: row.path, line_number: row.line})
                    SET f.signature = row.signature, f.docstring = row.docstring
                """,
                    rows=sigs[i : i + 1000],
                ).consume()
        print(f"signatures: {len(sigs)}")

        chunks = _load_chunks(s, root)
        linked = _load_linked_functions(s)
        classes = _load_classes(s)
        callees = _load_callees(s)

    # Build the per-chunk context updates outside the read session.
    updates = _compute_chunk_updates(chunks, linked, classes, callees, args.siblings)

    if args.write:
        with driver.session(database="neo4j") as s:
            for i in range(0, len(updates), 500):
                s.run(
                    """
                    UNWIND $rows AS row
                    MATCH (c:Chunk {path: row.path, chunk_index: row.idx})
                    SET c.context = row.context,
                        c.contextual_text = row.contextual_text,
                        c.defines = row.defines, c.uses = row.uses,
                        c.scope = row.scope,
                        c.after_names = row.after, c.before_names = row.before
                """,
                    rows=updates[i : i + 500],
                ).consume()

    if graph_driver is None:
        driver.close()
    # Report coverage statistics across all computed chunk updates.
    with_def = sum(1 for u in updates if u["defines"])
    with_scope = sum(1 for u in updates if u["scope"])
    with_uses = sum(1 for u in updates if u["uses"])
    with_sib = sum(1 for u in updates if u["after"] or u["before"])
    print(
        f"chunks {len(updates)}  defines {with_def}  scope {with_scope}  "
        f"uses {with_uses}  siblings {with_sib}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
