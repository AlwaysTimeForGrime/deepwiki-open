"""Load pyrefly SCIP indexes into a Relate graph.

Sibling of ``reflex`` with a different engine: the same SCIP inputs and a
schema subset (Repository / File / Function / Class / Variable nodes,
CONTAINS, FILE_REFERENCES, IMPORTS edges) emitted as Cypher for the ``relate``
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
from collections.abc import Iterator
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from .reflex.adapters.scip.decode import PyreflyScipDecoder
from .reflex.helpers.imports import find_import_edges
from .reflex.helpers.indexcheck import require_consistent
from .reflex.helpers.nodes import extract_nodes, occ_range
from .reflex.model.scip.index import ScipIndex

CHUNK = 500


def project_root(index: ScipIndex) -> Path:
    """Resolve the filesystem root recorded in a SCIP index's metadata.

    The SCIP ``project_root`` field is a URI (typically ``file://``). This
    function validates that it is a local file URI — rejecting remote schemes
    such as ``http`` or ``s3`` and non-local netlocs — then decodes percent
    escapes and converts the path to a platform-native, resolved ``Path``.

    Args:
        index: A parsed ``scip_pb2.Index`` message whose
            ``metadata.project_root`` field holds the URI to decode.

    Returns:
        The resolved absolute ``Path`` of the project root.

    Raises:
        SystemExit: If ``project_root`` is not a ``file://`` URI pointing at a
            local host.
    """
    uri = urlparse(index.metadata.project_root)
    if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
        raise SystemExit(
            f"project_root is not a local file URI: {index.metadata.project_root}"
        )
    return Path(url2pathname(unquote(uri.path))).resolve()


def q(value: object) -> str:
    """Render a Python value as a Cypher literal.

    Cypher uses single-quoted strings with ``''`` as the escape for a literal
    quote, and bare numbers. ``None`` maps to ``null`` and booleans map to
    ``true``/``false``.

    Args:
        value: The value to serialize; may be ``None``, ``bool``, ``int``,
            ``float``, ``str``, or a ``list``/``tuple``/``dict`` of those.

    Returns:
        A string containing the Cypher representation of ``value``.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(q(v) for v in value) + "]"
    if isinstance(value, dict):
        return (
            "{"
            + ", ".join(f"{k}: {q(v)}" for k, v in value.items())
            + "}"
        )
    return "'" + str(value).replace("'", "''") + "'"


def row_literal(row: dict[str, object]) -> str:
    """Serialize a single row dict as a Cypher map literal.

    Produces a string of the form ``{key: value, ...}`` where each value is
    rendered via :func:`q`, suitable for embedding in an ``UNWIND`` list.

    Args:
        row: A mapping of Cypher property names to Python values.

    Returns:
        A Cypher map literal string for the row.
    """
    return "{" + ", ".join(f"{k}: {q(v)}" for k, v in row.items()) + "}"


def chunks(rows: list[dict[str, object]], size: int = CHUNK) -> Iterator[list[dict[str, object]]]:
    """Yield successive ``size``-length slices of ``rows``.

    Args:
        rows: The list of row dicts to split.
        size: Maximum number of rows per yielded chunk.

    Yields:
        Lists of at most ``size`` row dicts, in order.
    """
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def emit_unwind(rows: list[dict[str, object]], body: str) -> str:
    """Emit ``UNWIND`` statements over literal row lists.

    Large row sets are split into chunks of :data:`CHUNK` so the generated
    Cypher stays within parser limits. Each chunk becomes one
    ``UNWIND [{...}, {...}] AS row`` statement followed by ``body``, with
    ``row`` bound to each map literal.

    Args:
        rows: Row dicts to bind as ``row`` in the generated statements.
        body: Cypher statement(s) to run once per row; may reference ``row``.

    Returns:
        A string of Cypher statements separated by ``;``.
    """
    out = []
    for chunk in chunks(rows):
        out.append(f"UNWIND [{', '.join(row_literal(r) for r in chunk)}] AS row\n{body}")
    return ";\n".join(out)


def build_graph(indexes: list[tuple[Path, ScipIndex]]) -> tuple[str, dict[str, int]]:
    """Build a Cypher script and statistics from parsed SCIP indexes.

    For each ``(path, index)`` pair this function:

    1. Resolves the project root and extracts node rows (Repository, File,
       Function, Class, Variable) via the reflex extraction helpers.
    2. Records non-definition occurrences that resolve to exactly one
       definition as REFERENCES edges.
    3. Resolves AST-level import edges among indexed Python files as
       IMPORTS edges.
    4. Emits ``MERGE``-based Cypher for files, symbol nodes, REFERENCES, and
       IMPORTS.

    Args:
        indexes: List of ``(scip_path, parsed_index)`` tuples produced by
            :func:`load_indexes`.

    Returns:
        A ``(script, stats)`` tuple where ``script`` is the full Cypher text
        and ``stats`` maps entity names (``repos``, ``files``, ``symbols``,
        ``references``, ``imports``, ``symbol_defs``) to their counts.
    """
    repos: list[dict[str, object]] = []
    files: list[dict[str, object]] = []
    symbol_rows: list[dict[str, object]] = []
    ref_rows: list[dict[str, object]] = []
    import_rows: list[dict[str, object]] = []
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

        # FILE_REFERENCES: non-definition occurrences resolving to exactly
        # one def. Named distinctly from reflex's REFERENCES on purpose:
        # this edge is File-scoped and includes call sites, while reflex's
        # REFERENCES is Function-scoped and excludes them — same predicate
        # name would mean different things on the two loaders.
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
        by_label.setdefault(str(row["label"]), []).append(row)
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
               MERGE (f)-[r:FILE_REFERENCES {line_number: row.line, column: row.col}]->(n)""",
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


def load_indexes(paths: list[Path]) -> list[tuple[Path, ScipIndex]]:
    """Decode and validate SCIP index files from disk.

    Each file is decoded into the Reflex SCIP domain index and checked for
    internal consistency via
    :func:`cerberus_bench.reflex.indexcheck.require_consistent`.

    Args:
        paths: Filesystem paths to ``.scip`` index files.

    Returns:
        A list of ``(path, index)`` tuples in the same order as ``paths``.

    Raises:
        SystemExit: Propagated from ``require_consistent`` when an index's
            references mostly fail to resolve to definitions.
    """
    decoder = PyreflyScipDecoder()
    out = []
    for path in paths:
        index = decoder.decode(path)
        require_consistent(index, str(path))
        out.append((path, index))
    return out


def main() -> int:
    """Command-line entry point for the SCIP-to-Relate loader.

    Parses arguments, loads the requested SCIP indexes, builds the Cypher
    graph script, prints summary statistics, and either writes the script to
    a file (``--out``), pipes it into ``relate query`` (``--write``), or —
    with neither flag — prints a dry-run notice.

    Args:
        None (reads ``sys.argv``).

    Returns:
        Process exit code: ``0`` on success or dry run, otherwise the exit
        code returned by the ``relate`` subprocess.
    """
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
