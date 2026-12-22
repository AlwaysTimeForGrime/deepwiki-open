"""Reflex round 2: audit edges against source.

The judge may *flag* an edge, never change it. LLM verdicts are recorded with
provenance; deterministic checks (span containment, import text) run without a
model at all.

    python -m cerberus_bench.reflex.audit --calls 200 --external 200 --write
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from neo4j import GraphDatabase
from openai import OpenAI

from .paths import REPO

PROMPT = """You audit one claim about a code graph.

Claim: `{caller}` (in {file}) calls `{callee}` {where}.
The source line at that position reads: `{call_site}`
Qualified names (`builtins.get`, `pathlib.write_text`) describe the method on that
type and need not appear verbatim; `super().__init__()` supports a base-class
`__init__` claim. Truncation (`# ... truncated`) is not evidence against a claim.

Use only the source shown. `holds` means the source supports the claim.
`suspect` means the source contradicts it, or the call is to something else.
Dynamic dispatch (getattr, dict of handlers, registries) still counts as a call
if the code clearly routes to that name — say so in the reason.

Return JSON only: {{"verdict": "holds" or "suspect", "reason": "at most 12 words"}}

Caller source:
```python
{caller_source}
```

{callee_block}
"""


def sha() -> str:
    return hashlib.sha256(PROMPT.encode("utf-8")).hexdigest()[:16]


# pyrefly: ignore[implicit-any-type-argument]
def parse_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no json")
    return json.loads(match.group(0))


def read_lines(path: Path, cache: dict[Path, list[str]]) -> list[str]:
    if path not in cache:
        try:
            cache[path] = path.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
        except OSError:
            cache[path] = []
    return cache[path]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", type=int, default=100)
    ap.add_argument("--external", type=int, default=100)
    ap.add_argument("--model", default="gpt-5.4-mini")
    ap.add_argument("--iter", type=int, default=2)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    random.seed(args.seed)

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        calls = [
            dict(r)
            for r in s.run(
                """
            MATCH (a:Function)-[r:CALLS]->(b:Function)
            WHERE a.path STARTS WITH $prefix AND b.path STARTS WITH $prefix
            RETURN a.path AS apath, a.line_number AS aline, a.end_line AS aend,
                   a.name AS aname, b.name AS bname, b.path AS bpath,
                   b.line_number AS bline, r.line_number AS call_line
        """,
                prefix=REPO.as_posix() + "/",
            )
        ]
        # One dependency = (caller, callee, line, col); parallel edges differ
        # only by source, so group them and keep the sources as evidence.
        external = [
            dict(r)
            for r in s.run(
                """
            MATCH (a:Function)-[r:CALLS_EXTERNAL]->(e:ExternalFunction)
            WHERE a.path STARTS WITH $prefix
            WITH a, e, r.line_number AS call_line, r.call_col AS call_col,
                 collect(DISTINCT r.source) AS sources
            RETURN a.path AS apath, a.line_number AS aline, a.end_line AS aend,
                   a.name AS aname, e.qualified_name AS callee,
                   call_line, call_col, sources
        """,
                prefix=REPO.as_posix() + "/",
            )
        ]
    driver.close()

    random.shuffle(calls)
    random.shuffle(external)
    calls, external = calls[: args.calls], external[: args.external]
    dual = sum(1 for r in external if len(r.get("sources") or []) > 1)
    print(
        f"sampled calls={len(calls)} external={len(external)}"
        f" (dual-source {dual})"
    )

    client = OpenAI()
    cache: dict[Path, list[str]] = {}
    prompt_sha = sha()
    # pyrefly: ignore[implicit-any-type-argument]
    verdicts: list[dict] = []

    # pyrefly: ignore[implicit-any-type-argument]
    def judge(kind: str, row: dict) -> dict | None:
        lines = read_lines(Path(row["apath"]), cache)
        start, end = row["aline"], row["aend"] or row["aline"]
        body = "\n".join(lines[start - 1 : min(end, start + 120)])
        if not body:
            return None
        if len(body) > 3500:
            body = body[:3500] + "\n# ... truncated"
        if kind == "CALLS":
            callee = row["bname"]
            callee_lines = read_lines(Path(row["bpath"]), cache)
            snippet = "\n".join(callee_lines[row["bline"] - 1 : row["bline"] + 4])
            callee_block = (
                f"Callee definition ({row['bpath'].rsplit('/', 1)[-1]}:"
                f"{row['bline']}):\n```python\n{snippet}\n```"
            )
            where = f"at line {row['call_line']}"
        else:
            callee = row["callee"]
            callee_block = f"Callee: `{callee}` (external, source not shown)"
            where = f"at line {row['call_line']}"

        call_site = ""
        if 1 <= row["call_line"] <= len(lines):
            call_site = lines[row["call_line"] - 1].strip()
        prompt = PROMPT.format(
            caller=row["aname"],
            file=Path(row["apath"]).name,
            callee=callee,
            where=where,
            call_site=call_site,
            caller_source=body,
            callee_block=callee_block,
        )
        try:
            response = client.chat.completions.create(
                model=args.model,
                temperature=0,
                messages=[{"role": "user", "content": prompt}],
            )
            payload = parse_json(response.choices[0].message.content or "")
        except Exception as exc:  # noqa: BLE001 - a failed verdict is skipped, not fatal
            print(f"  skip {row['aname']}: {type(exc).__name__}")
            return None
        verdict = payload.get("verdict")
        if verdict not in ("holds", "suspect"):
            return None
        return {
            "kind": kind,
            "apath": row["apath"],
            "aline": row["aline"],
            "callee": callee,
            "bpath": row.get("bpath"),
            "bline": row.get("bline"),
            "call_line": row["call_line"],
            "call_col": row.get("call_col"),
            "sources": row.get("sources"),
            "verdict": verdict,
            "reason": (payload.get("reason") or "")[:160],
            "iter": args.iter,
            "model": args.model,
            "sha": prompt_sha,
        }

    jobs = [("CALLS", r) for r in calls] + [("CALLS_EXTERNAL", r) for r in external]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        # pyrefly: ignore[implicit-any-lambda]
        for item in pool.map(lambda job: judge(*job), jobs):
            if item:
                verdicts.append(item)

    for kind in ("CALLS", "CALLS_EXTERNAL"):
        rows = [v for v in verdicts if v["kind"] == kind]
        suspects = [v for v in rows if v["verdict"] == "suspect"]
        if rows:
            print(
                f"{kind:15} audited {len(rows):4}  suspect {len(suspects):3} "
                f"({len(suspects) / len(rows) * 100:.1f}%)"
            )
            for v in suspects[:5]:
                print(
                    f"   {Path(v['apath']).name}:{v['call_line']} -> {v['callee']}  {v['reason']}"
                )

    if args.write:
        driver = GraphDatabase.driver(
            os.environ["NEO4J_URI"],
            auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
        )
        with driver.session(database="neo4j") as s:
            s.run(
                """
                UNWIND $rows AS row
                MATCH (a:Function {path: row.apath, line_number: row.aline})
                OPTIONAL MATCH (a)-[r:CALLS]->(b:Function {path: row.bpath, line_number: row.bline})
                WHERE row.kind = 'CALLS' AND r.line_number = row.call_line
                SET r.reflex_audit = row.verdict, r.reflex_audit_reason = row.reason,
                    r.reflex_iter = row.iter, r.reflex_model = row.model
            """,
                rows=verdicts,
            ).consume()
            s.run(
                """
                UNWIND $rows AS row
                MATCH (a:Function {path: row.apath, line_number: row.aline})
                OPTIONAL MATCH (a)-[r:CALLS_EXTERNAL]->(e:ExternalFunction {qualified_name: row.callee})
                WHERE row.kind = 'CALLS_EXTERNAL' AND r.line_number = row.call_line
                  AND r.call_col = row.call_col
                SET r.reflex_audit = row.verdict, r.reflex_audit_reason = row.reason,
                    r.reflex_iter = row.iter, r.reflex_model = row.model
            """,
                rows=verdicts,
            ).consume()
        driver.close()
        print("written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
