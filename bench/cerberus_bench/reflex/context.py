# pyrefly: ignore[internal-error]
"""Fill signatures/docstrings, then build chunk context and contextual text.

Everything comes from the graph (CHUNK_OF, CONTAINS, CALLS) except the
signature and docstring, which come from the AST that produced the nodes.

    python chunk_context.py --root bench --siblings 1 --write
"""

from __future__ import annotations

import argparse
import ast
import os
from collections import defaultdict
from pathlib import Path

from neo4j import GraphDatabase

from .paths import REPO


# pyrefly: ignore[missing-attribute]
def signature_of(node: ast.AST) -> str:
    # pyrefly: ignore[missing-attribute]
    args = ast.unparse(node.args)
    returns = (
        # pyrefly: ignore[missing-attribute]
        f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) else ""
    )
    return f"{node.name}({args}){returns}"


# pyrefly: ignore[implicit-any-type-argument]
def collect_signatures(root: Path) -> list[dict]:
    rows = []
    for path in sorted(root.rglob("*.py")):
        if any(p in {".venv", "__pycache__", "_build"} for p in path.parts):
            continue
        try:
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                rows.append(
                    {
                        "path": path.as_posix(),
                        "line": node.lineno,
                        "signature": signature_of(node),
                        # pyrefly: ignore[missing-attribute]
                        "docstring": (ast.get_docstring(node) or "")[:500],
                    }
                )
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--siblings", type=int, default=1)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    root = REPO / args.root

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        sigs = collect_signatures(root)
        if args.write:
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

        chunks = {
            r["key"]: dict(r)
            for r in s.run("""
            MATCH (c:Chunk) RETURN c.path + '#' + toString(c.chunk_index) AS key,
                   c.path AS path, c.chunk_index AS idx, c.start_line AS start,
                   c.end_line AS end, c.relative_path AS rel, c.text AS text
        """)
        }

        linked = defaultdict(list)
        # pyrefly: ignore[internal-error]
        for r in s.run("""
            MATCH (c:Chunk)-[:CHUNK_OF]->(f:Function)
            RETURN c.path + '#' + toString(c.chunk_index) AS key,
                   f.name AS name, f.line_number AS line, f.signature AS sig
        """):
            linked[r["key"]].append(
                {"name": r["name"], "line": r["line"], "sig": r["sig"]}
            )

        classes = defaultdict(list)
        for r in s.run(
            "MATCH (k:Class) RETURN k.path AS path, k.name AS name, "
            "k.line_number AS line, k.end_line AS end"
        ):
            classes[r["path"]].append(dict(r))

        callees = defaultdict(list)
        for r in s.run("""
            MATCH (f:Function)-[:CALLS]->(u:Function)
            RETURN f.path AS path, f.line_number AS line, u.name AS name
        """):
            if not r["name"].endswith(
                (
                    ".__init__",
                    ".__new__",
                    ".__call__",
                    ".__enter__",
                    ".__exit__",
                    ".__repr__",
                    ".__eq__",
                    ".__hash__",
                )
            ):
                callees[(r["path"], r["line"])].append(r["name"])
        for r in s.run("""
            MATCH (f:Function)-[:CALLS_EXTERNAL]->(e:ExternalFunction)
            RETURN f.path AS path, f.line_number AS line, e.qualified_name AS name
        """):
            if not r["name"].endswith(
                (
                    ".__init__",
                    ".__new__",
                    ".__call__",
                    ".__enter__",
                    ".__exit__",
                    ".__repr__",
                    ".__eq__",
                    ".__hash__",
                )
            ):
                callees[(r["path"], r["line"])].append(r["name"])

    updates = []
    by_path = defaultdict(list)
    for key, c in chunks.items():
        by_path[c["path"]].append((c["idx"], key))

    for path, items in by_path.items():
        items.sort()
        for idx, key in items:
            c = chunks[key]
            # pyrefly: ignore[internal-error]
            fns = linked.get(key, [])
            defines = [f for f in fns if c["start"] <= f["line"] <= c["end"]]
            outer = [f for f in fns if f["line"] < c["start"]]
            outer.sort(key=lambda f: f["line"])

            cls = [
                k
                # pyrefly: ignore[internal-error]
                for k in classes.get(path, [])
                if k["line"] <= c["start"] and k["end"] >= c["end"]
            ]
            cls.sort(key=lambda k: k["line"])

            # pyrefly: ignore[internal-error]
            scope = ""
            # pyrefly: ignore[internal-error]
            if cls:
                scope = cls[-1]["name"]
                # pyrefly: ignore[internal-error]
                if outer:
                    scope += " > " + outer[-1]["name"]
            # pyrefly: ignore[internal-error]
            elif outer:
                # pyrefly: ignore[internal-error]
                scope = outer[-1]["name"]

            # pyrefly: ignore[internal-error]
            defined = [f["name"] for f in defines]
            # pyrefly: ignore[internal-error]
            uses = []
            for f in defines:
                # pyrefly: ignore[internal-error]
                for name in callees.get((path, f["line"]), []):
                    if name not in defined and name not in uses:
                        uses.append(name)

            # pyrefly: ignore[internal-error]
            pos = next(i for i, (_, k) in enumerate(items) if k == key)
            # "Before" is the text before this chunk in the file, "after" is what
            # follows it. These were the wrong way round, so every context line
            # named the neighbours under the opposite heading.
            before = [
                n
                for _, k in items[max(0, pos - args.siblings) : pos]
                for n in [f["name"] for f in linked.get(k, [])]
            ]
            after = [
                n
                # pyrefly: ignore[internal-error]
                for _, k in items[pos + 1 : pos + 1 + args.siblings]
                for n in [f["name"] for f in linked.get(k, [])]
            ]

            # pyrefly: ignore[internal-error]
            signature_text = [f["sig"] or f["name"] for f in defines]
            # pyrefly: ignore[internal-error]
            context = "# " + c["rel"]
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
                    "contextual_text": context + "\n\n" + (c["text"] or ""),
                }
            )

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

    driver.close()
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
