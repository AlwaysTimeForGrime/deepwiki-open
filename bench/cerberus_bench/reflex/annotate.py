"""Reflex round 1: propose `role` + `purpose` for functions, from subgraph + source.

Writes append-only provenance (`reflex_iter`, `reflex_model`, `reflex_prompt_sha`)
and never touches identity or edges.

    python -m cerberus_bench.reflex.annotate --root bench/cerberus_bench/runners --write
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase
from openai import OpenAI

from .ports.cypher.session import QuerySession
from .paths import REPO

ROLES = (
    "entrypoint",
    "orchestrator",
    "adapter",
    "policy",
    "parser",
    "formatter",
    "validator",
    "io",
    "model",
    "utility",
    "test-helper",
    "other",
)

PROMPT = """You label one code unit inside a repository graph.

Use only the source shown and the graph facts. Do not speculate about behaviour
that the code does not show. If the code is a thin wrapper, say so.

Return JSON only:
{{"role": one of {roles}, "purpose": "one sentence, at most 20 words, describing what this unit does for its callers"}}

Unit: {name}
File: {file}
Signature: {signature}
Enclosing class: {scope}
Calls: {calls}
Called by: {callers}

Source:
```python
{source}
```
"""


def prompt_sha() -> str:
    return hashlib.sha256(PROMPT.encode("utf-8")).hexdigest()[:16]


def node_rows(session: QuerySession, prefix: str) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in session.run(
            """
        MATCH (f:Function) WHERE f.path STARTS WITH $prefix
        RETURN f.path AS path, f.relative_path AS relative_path,
               f.line_number AS line, f.end_line AS end_line,
               f.name AS name, coalesce(f.signature, f.name) AS signature
        ORDER BY f.path, f.line_number
    """,
            prefix=prefix,
        )
    ]


def edges(
    session: QuerySession, prefix: str
) -> tuple[
    dict[tuple[str, int], list[str]],
    dict[tuple[str, int], list[str]],
    dict[tuple[str, int], list[str]],
]:
    calls: dict[tuple[str, int], list[str]] = {}
    callers: dict[tuple[str, int], list[str]] = {}
    external: dict[tuple[str, int], list[str]] = {}
    for r in session.run(
        """
        MATCH (a:Function)-[:CALLS]->(b:Function)
        WHERE a.path STARTS WITH $prefix OR b.path STARTS WITH $prefix
        RETURN a.path AS ap, a.line_number AS al, a.name AS an,
               b.name AS bn, b.path AS bp, b.line_number AS bl
    """,
        prefix=prefix,
    ):
        calls.setdefault((r["ap"], r["al"]), []).append(r["bn"])
        callers.setdefault((r["bp"], r["bl"]), []).append(r["an"])
    for r in session.run(
        """
        MATCH (a:Function)-[:CALLS_EXTERNAL]->(e:ExternalFunction)
        WHERE a.path STARTS WITH $prefix
        RETURN a.path AS ap, a.line_number AS al, e.qualified_name AS qn
    """,
        prefix=prefix,
    ):
        external.setdefault((r["ap"], r["al"]), []).append(r["qn"])
    return calls, callers, external


def parse_json(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no json object in response")
    return json.loads(match.group(0))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench/cerberus_bench/runners")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--model", default="gpt-5.4-mini")
    ap.add_argument("--iter", type=int, default=1)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    # Trailing separator: a bare prefix also matches sibling directories like
    # `bench_extra/`.
    prefix = (REPO / args.root).as_posix() + "/"
    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        rows = node_rows(s, prefix)
        calls, callers, external = edges(s, prefix)
        classes = defaultdict(list)
        for r in s.run(
            """
            MATCH (k:Class) WHERE k.path STARTS WITH $prefix
            RETURN k.path AS path, k.name AS name,
                   k.line_number AS line, k.end_line AS end
        """,
            prefix=prefix,
        ):
            classes[r["path"]].append(dict(r))
    driver.close()
    if args.limit:
        rows = rows[: args.limit]

    client = OpenAI()
    sources: dict[Path, list[str]] = {}
    sha = prompt_sha()

    def annotate(row: dict[str, Any]) -> dict[str, Any] | None:
        path = Path(row["path"])
        if path not in sources:
            try:
                sources[path] = path.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines()
            except OSError:
                return None
        lines = sources[path]
        start, end = row["line"], row["end_line"] or row["line"]
        body = "\n".join(lines[start - 1 : end])
        if len(body) > 4000:
            body = body[:4000] + "\n# ... truncated"
        key = (row["path"], row["line"])
        enclosing = [
            k
            for k in classes.get(row["path"], [])
            if k["line"] <= start and (k["end"] or k["line"]) >= end
        ]
        scope = enclosing[-1]["name"] if enclosing else "none"
        facts = {
            "roles": list(ROLES),
            "name": row["name"],
            "file": row["relative_path"],
            "signature": row["signature"],
            "scope": scope,
            "calls": ", ".join(
                sorted(set(calls.get(key, []) + external.get(key, [])))[:8]
            )
            or "none",
            "callers": ", ".join(sorted(set(callers.get(key, [])))[:8]) or "none",
            "source": body,
        }
        prompt = PROMPT.format(**facts)
        try:
            response = client.chat.completions.create(
                model=args.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
            )
            payload = parse_json(response.choices[0].message.content or "")
        except Exception as exc:  # noqa: BLE001 - a failed proposal is skipped, not fatal
            print(f"  skip {row['name']}: {type(exc).__name__}")
            return None
        role = payload.get("role") if payload.get("role") in ROLES else "other"
        purpose = (payload.get("purpose") or "").strip()
        if not purpose:
            return None
        return {
            "path": row["path"],
            "line": row["line"],
            "role": role,
            "purpose": purpose[:200],
            "iter": args.iter,
            "model": args.model,
            "sha": sha,
        }

    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for item in pool.map(annotate, rows):
            if item:
                results.append(item)
                print(
                    f"  {item['role']:12} {Path(item['path']).name}:{item['line']}  {item['purpose'][:70]}"
                )

    print(f"annotated {len(results)}/{len(rows)}")
    if not args.write:
        return 0

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        for i in range(0, len(results), 200):
            s.run(
                """
                UNWIND $rows AS row
                MATCH (f:Function {path: row.path, line_number: row.line})
                SET f.reflex_role = row.role,
                    f.reflex_purpose = row.purpose,
                    f.reflex_iter = row.iter,
                    f.reflex_model = row.model,
                    f.reflex_prompt_sha = row.sha
            """,
                rows=results[i : i + 200],
            ).consume()
    driver.close()
    print("written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
