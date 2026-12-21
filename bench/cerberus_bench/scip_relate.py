"""Load pyrefly SCIP indexes into a Relate graph.

Sibling of ``reflex`` with a different engine: the same SCIP inputs and a
schema subset (Repository / File / Function / Class / Variable nodes,
CONTAINS, REFERENCES, IMPORTS edges) emitted as Cypher for the ``relate``
CLI. Extraction reuses the reflex writers' pure functions; nothing here
touches Neo4j.

    relate --version
    uv run --project bench python -m cerberus_bench.scip_relate \
        --scip index.scip --database data/relate/cerberus.rl --write
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from .reflex import scip_pb2
from .reflex.imports import find_import_edges
from .reflex.indexcheck import require_consistent
from .reflex.nodes import extract_nodes, occ_range

CHUNK = 500


# pyrefly: ignore[implicit-any-parameter]
def project_root(index) -> Path:
    uri = urlparse(index.metadata.project_root)
    if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
        raise SystemExit(
            f"project_root is not a local file URI: {index.metadata.project_root}"
        )
    return Path(url2pathname(unquote(uri.path))).resolve()


# pyrefly: ignore[implicit-any-parameter]
def q(value) -> str:
    """Cypher literal: strings single-quoted with '' escapes, ints bare."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def row_literal(row: dict[str, object]) -> str:
    return "{" + ", ".join(f"{k}: {q(v)}" for k, v in row.items()) + "}"


def chunks(rows: list[dict[str, object]], size: int = CHUNK):
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def emit_unwind(rows: list[dict[str, object]], body: str) -> str:
    """UNWIND literal-list statements, `row` bound for `body`."""
    out = []
    for chunk in chunks(rows):
        out.append(f"UNWIND [{', '.join(row_literal(r) for r in chunk)}] AS row\n{body}")
    return ";\n".join(out)


def build_graph(indexes: list[tuple[Path, object]]) -> tuple[str, dict[str, int]]:
    """SCIP indexes -> (cypher script, stats)."""
    # pyrefly: ignore[implicit-any-empty-container]
    repos, files, symbol_rows, ref_rows, import_rows = [], [], [], [], []
    symbol_defs: dict[str, list[dict[str, object]]] = {}

    for scip_path, index in indexes:
        root = project_root(index)
        rows, file_map = extract_nodes(index, root)
        rel_paths = {rel for rel in file_map.values()}

        repos.append({"path": root.as_posix(), "name": root.name})
        for abspath, rel in file_map.items():
            files.append(
                {
                    "path": abspath,
                    "name": Path(abspath).name,
                    "rel": rel,
                    "root": root.as_posix(),
                    "root_name": root.name,
                    "lang": "python",
                }
            )
        for row in rows:
            row = dict(row)
            row["rel"] = row["path"].removeprefix(root.as_posix() + "/")
            symbol_rows.append(row)
            symbol_defs.setdefault(row["symbol"], []).append(row)

        # REFERENCES: non-definition occurrences resolving to exactly one def.
        # pyrefly: ignore[missing-attribute]
        for doc in index.documents:
            src = (root / doc.relative_path).as_posix()
            for occ in doc.occurrences:
                if occ.symbol_roles & 1 or not occ.symbol:
                    continue
                targets = symbol_defs.get(occ.symbol, [])
                if len(targets) != 1:
                    continue
                line, col, _ = occ_range(occ)
                ref_rows.append(
                    {
                        "src": src,
                        "line": line,
                        "col": col,
                        "name": targets[0]["name"],
                        "path": targets[0]["path"],
                        "tline": targets[0]["line"],
                        "occ": targets[0]["occ"],
                    }
                )

        # IMPORTS: AST direct imports restricted to indexed documents.
        py_files = [root / rel for rel in rel_paths if rel.endswith(".py")]
        import_rows.extend(find_import_edges(root, py_files))

    statements = []

    statements.append(
        emit_unwind(
            files,
            """MERGE (r:Repository {path: row.root})
               SET r.name = row.root_name, r.is_dependency = false
               MERGE (f:File {path: row.path})
               SET f.name = row.name, f.relative_path = row.rel,
                   f.language = row.lang, f.is_dependency = false
               MERGE (r)-[:CONTAINS]->(f)""",
        )
    )

    by_label: dict[str, list[dict[str, object]]] = {}
    for row in symbol_rows:
        by_label.setdefault(row["label"], []).append(row)
    for label, rows in by_label.items():
        statements.append(
            emit_unwind(
                rows,
                f"""MERGE (n:`{label}` {{name: row.name, path: row.path,
                                     line_number: row.line, occurrence_index: row.occ}})
                   SET n.end_line = row.end_line, n.lang = 'python',
                       n.is_dependency = false, n.relative_path = row.rel
                   WITH n, row
                   MATCH (f:File {{path: row.path}})
                   MERGE (f)-[:CONTAINS]->(n)""",
            )
        )

    statements.append(
        emit_unwind(
            ref_rows,
            """MATCH (f:File {path: row.src})
               MATCH (n {name: row.name, path: row.path,
                         line_number: row.tline, occurrence_index: row.occ})
               MERGE (f)-[r:REFERENCES {line_number: row.line, column: row.col}]->(n)""",
        )
    )

    statements.append(
        emit_unwind(
            import_rows,
            """MATCH (a:File {path: row.src})
               MATCH (b:File {path: row.dst})
               MERGE (a)-[r:IMPORTS]->(b)
               SET r.source = 'ast-imports'""",
        )
    )

    stats = {
        "repos": len(repos),
        "files": len(files),
        "symbols": len(symbol_rows),
        "references": len(ref_rows),
        "imports": len(import_rows),
        "symbol_defs": len(symbol_defs),
    }
    return "\n;\n".join(statements), stats


def load_indexes(paths: list[Path]) -> list[tuple[Path, object]]:
    out = []
    for path in paths:
        # pyrefly: ignore[missing-attribute]
        index = scip_pb2.Index()
        index.ParseFromString(path.read_bytes())
        require_consistent(index, str(path))
        out.append((path, index))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scip", type=Path, action="append", required=True)
    ap.add_argument(
        "--database",
        default="data/relate/cerberus.rl",
        help="relate database path (.rl file or directory)",
    )
    ap.add_argument("--out", type=Path, help="write cypher to file instead of loading")
    ap.add_argument(
        "--write",
        action="store_true",
        help="pipe the cypher into `relate query --database`",
    )
    args = ap.parse_args()

    indexes = load_indexes(args.scip)
    script, stats = build_graph(indexes)
    print(json.dumps(stats, indent=2))

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(script, encoding="utf-8")
        print(f"wrote {args.out} ({len(script) / 1e6:.1f} MB)")
        return 0

    if args.write:
        relate = shutil.which("relate")
        if not relate:
            raise SystemExit(
                "relate CLI not found on PATH; install it or use --out"
            )
        db = Path(args.database)
        db.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [relate, "query", "--database", str(db)],
            input=script,
            text=True,
            capture_output=True,
        )
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return proc.returncode

    print("dry run: pass --out <file> or --write to emit/load")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
