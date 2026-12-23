"""Structural gaps: module layer, decorators, raises.

- `Module` nodes own files (`Module-[:CONTAINS]->File`), derived from the import
  root, so imports have a package layer instead of only file-to-file edges.
- `DECORATED_BY` edges from SCIP occurrences at decorator positions.
- `RAISES` edges from `raise X(...)` to the class it constructs.

Deterministic: SCIP decides the symbol, AST decides the position.

    python -m cerberus_bench.reflex.structure --root bench --scip bench.scip --write
"""

from __future__ import annotations

import argparse
import ast
import os
import re
from pathlib import Path
from typing import Any

from .indexcheck import require_consistent
from .model.scip.index import ScipIndex
from ._sources import iter_python_files, parse_python_ast, read_python_source
from .paths import REPO, module_of
from .positions import ast_col_to_scip, callee_token_pos


# pyrefly: ignore[missing-attribute]
def _names_self(expr: ast.AST, cls_name: str, receiver: str | None) -> bool:
    """Check whether an expression refers to the class being defined.

    The registry must live on this class, not on any object with the same
    attribute name — ``Other._registry`` is a different mapping.

    Args:
        expr: The AST expression to test (typically the value of an
            ``ast.Attribute`` or ``ast.Subscript``).
        cls_name: The name of the enclosing class, as it appears in source.
        receiver: The name of the method's first parameter (``self``/``cls``
            by convention, but any name is accepted). ``None`` for plain
            functions, which have no implicit receiver.

    Returns:
        ``True`` when ``expr`` is a ``Name`` node referencing either the
        class name or the method receiver.
    """
    # pyrefly: ignore[missing-attribute]
    return isinstance(expr, ast.Name) and expr.id in {cls_name, receiver}


# pyrefly: ignore[missing-attribute]
def subclass_registry(cls: ast.ClassDef) -> tuple[str, int, str, str] | None:
    """Detect the self-registration idiom in a class.

    Returns ``(factory, factory_line, guard_attribute, registry_attribute)`` when
    the class has an ``__init_subclass__`` that stores the new subclass in a
    class-level mapping, and another method that reads that same mapping.

    Nothing here names the repository's classes or its attribute conventions: the
    mapping attribute is whatever the assignment targets, the guard is whatever
    ``getattr`` reads, and the factory is whichever sibling method indexes that
    mapping. A different name for the mapping is found just as well as
    ``_registry``; a different registration mechanism is not this shape and is
    simply not matched.

    Args:
        cls: The ``ast.ClassDef`` node to inspect.

    Returns:
        A tuple of ``(factory_name, factory_lineno, guard_attribute,
        registry_attribute)`` when the idiom is found, otherwise ``None``.
        ``guard_attribute`` is the empty string when no ``getattr`` guard is
        present in ``__init_subclass__``.
    """
    registry = None
    guard = None
    # pyrefly: ignore[internal-error]
    for node in cls.body:
        # pyrefly: ignore[missing-attribute]
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name != "__init_subclass__":
            continue
        # The receiver name is whatever the first parameter is called; it is
        # not assumed to be ``cls``.
        cls_arg = node.args.args[0].arg if node.args.args else "cls"
        # pyrefly: ignore[missing-attribute]
        for inner in ast.walk(node):
            # Look for the registration guard: ``getattr(cls, "<attr>", ...)``
            # whose second argument is a string literal naming the attribute
            # that must be set on each subclass.
            if (
                # pyrefly: ignore[missing-attribute]
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Name)  # pyrefly: ignore[missing-attribute]
                and inner.func.id == "getattr"
                and len(inner.args) >= 2
                and isinstance(inner.args[1], ast.Constant)  # pyrefly: ignore[missing-attribute]
                and isinstance(inner.args[1].value, str)
            ):
                guard = inner.args[1].value
        # pyrefly: ignore[missing-attribute]
        for inner in ast.walk(node):
            # Find ``cls._registry[...] = cls`` — an assignment whose value is
            # the receiver itself and whose target subscripts an attribute on
            # the class. The attribute name becomes the registry name.
            # pyrefly: ignore[missing-attribute]
            if isinstance(inner, ast.Assign):
                target, value = inner.targets[0], inner.value
            # pyrefly: ignore[missing-attribute]
            elif isinstance(inner, ast.AugAssign):
                target, value = inner.target, inner.value
            else:
                continue
            # pyrefly: ignore[missing-attribute]
            if not isinstance(value, ast.Name) or value.id != cls_arg:
                continue  # not storing the subclass itself
            # pyrefly: ignore[missing-attribute]
            if not isinstance(target, ast.Subscript):
                continue
            container = target.value
            if (
                # pyrefly: ignore[missing-attribute]
                isinstance(container, ast.Attribute)
                and _names_self(container.value, cls.name, cls_arg)
            ):
                registry = container.attr
                break
    if registry is None:
        return None

    factory = None
    for node in cls.body:
        # pyrefly: ignore[missing-attribute]
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name == "__init_subclass__":
            continue  # writes the registry; it does not dispatch through it
        receiver = node.args.args[0].arg if node.args.args else None
        # pyrefly: ignore[missing-attribute]
        for inner in ast.walk(node):
            # A factory reads the registry either by subscripting it
            # (``cls._registry[key]``) or by calling ``.get`` on it.
            reads = (
                isinstance(inner, ast.Subscript)  # pyrefly: ignore[missing-attribute]
                and isinstance(inner.ctx, ast.Load)  # pyrefly: ignore[missing-attribute]
                and isinstance(inner.value, ast.Attribute)  # pyrefly: ignore[missing-attribute]
                and inner.value.attr == registry
                and _names_self(inner.value.value, cls.name, receiver)
            ) or (
                isinstance(inner, ast.Call)  # pyrefly: ignore[missing-attribute]
                and isinstance(inner.func, ast.Attribute)  # pyrefly: ignore[missing-attribute]
                and inner.func.attr == "get"
                and isinstance(inner.func.value, ast.Attribute)  # pyrefly: ignore[missing-attribute]
                and inner.func.value.attr == registry
                and _names_self(inner.func.value.value, cls.name, receiver)
            )
            if reads:
                factory = node
                break
        if factory:
            break
    if factory is None:
        return None
    return factory.name, factory.lineno, guard or "", registry


# pyrefly: ignore[missing-attribute]
def class_literal(cls: ast.ClassDef, attribute: str) -> str | None:
    """Return the string literal a class body assigns to ``attribute``.

    Args:
        cls: The ``ast.ClassDef`` node to inspect.
        attribute: The name of the class-level attribute to look up.

    Returns:
        The assigned string value when a simple ``attribute = "..."``
        assignment exists in the class body, otherwise ``None``.
    """
    for node in cls.body:
        if (
            # pyrefly: ignore[missing-attribute]
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)  # pyrefly: ignore[missing-attribute]
            and isinstance(node.value.value, str)
            and any(isinstance(t, ast.Name) and t.id == attribute for t in node.targets)  # pyrefly: ignore[missing-attribute]
        ):
            return node.value.value
    return None


# pyrefly: ignore[implicit-any-parameter]
def derive_dispatch(session, root: Path) -> tuple[int, int]:
    """Materialise the self-registration dispatch set.

    A base class whose ``__init_subclass__`` writes each subclass into a
    registry, plus a factory that reads that registry, means the factory can
    return any registered subclass. A static call graph cannot see that, so the
    set is derived from two facts the graph already holds: the registry shape
    (AST) and the inheritance chain (SCIP).

    The edge is an over-approximation and says so: the key is a runtime argument,
    so any subclass whose registration guard is satisfied is a candidate.

    Args:
        session: An open Neo4j driver session used to query ``INHERITS``
            edges and write ``REGISTERED_IN`` / ``DISPATCHES_TO`` edges.
        root: Directory tree scanned for ``*.py`` files; virtualenvs,
            ``__pycache__``, and ``_build`` directories are skipped.

    Returns:
        A ``(edges_written, edges_written)`` tuple — both counts are the
        number of dispatch rows materialised (the second count is kept for
        symmetry with callers that report candidate vs. written counts).
    """
    # pyrefly: ignore[missing-attribute]
    trees: dict[Path, ast.AST] = {}
    # pyrefly: ignore[missing-attribute]
    classes: dict[tuple[str, int], ast.ClassDef] = {}
    bases = []
    for path in iter_python_files(root):
        tree = parse_python_ast(path)
        if tree is None:
            continue
        trees[path] = tree
        for node in tree.body:
            # pyrefly: ignore[missing-attribute]
            if not isinstance(node, ast.ClassDef):
                continue
            classes[(path.as_posix(), node.lineno)] = node
            found = subclass_registry(node)
            if found:
                factory_name, factory_line, attribute, registry = found
                bases.append(
                    (
                        path.as_posix(),
                        node.lineno,
                        node.name,
                        factory_name,
                        factory_line,
                        attribute,
                        registry,
                    )
                )
    if not bases:
        return 0, 0

    rows = []
    for path, line, name, factory, factory_line, attribute, registry in bases:
        # Find every class that (transitively) inherits from this base; each
        # one is potentially reachable through the factory.
        impls = [
            dict(r)
            for r in session.run(
                """
            MATCH (base:Class {path: $path, line_number: $line})
            MATCH (impl:Class)-[:INHERITS*1..10]->(base)
            RETURN impl.path AS path, impl.line_number AS line
        """,
                path=path,
                line=line,
            )
        ]
        for impl in impls:
            cls = classes.get((impl["path"], impl["line"]))
            if cls is None:
                continue
            value = class_literal(cls, attribute) if attribute else None
            if attribute and value is None:
                continue  # does not satisfy the registration guard
            rows.append(
                {
                    "path": impl["path"],
                    "line": impl["line"],
                    "base_path": path,
                    "base_line": line,
                    "factory_line": factory_line,
                    "attribute": attribute,
                    "value": value or "",
                    "registry": registry,
                }
            )

    if rows:
        # Write two edge types per row: REGISTERED_IN links the subclass to
        # the base that registered it, and DISPATCHES_TO links the factory
        # method to each subclass it can return.
        session.run(
            """
            UNWIND $rows AS row
            MATCH (impl:Class {path: row.path, line_number: row.line})
            MATCH (base:Class {path: row.base_path, line_number: row.base_line})
            MATCH (factory:Function {path: row.base_path, line_number: row.factory_line})
            MERGE (impl)-[reg:REGISTERED_IN]->(base)
              SET reg.attribute = row.attribute, reg.value = row.value,
                  reg.registry = row.registry, reg.source = 'ast'
            MERGE (factory)-[d:DISPATCHES_TO]->(impl)
              SET d.attribute = row.attribute, d.value = row.value,
                  d.registry = row.registry, d.method = 'self-registration',
                  d.confidence = 'over-approximation',
                  d.source = 'ast+inherits'
        """,
            rows=rows,
        ).consume()
    return len(rows), len(rows)


# pyrefly: ignore[missing-attribute]
def expr_position(node: ast.AST) -> tuple[int, int] | None:
    """Return the source position of the name a decorator/exception resolves through.

    For a call like ``@dec(...)`` or ``raise ValueError(...)`` the position of
    the callee (``dec`` / ``ValueError``) is returned, matching where SCIP
    places the resolved symbol. For dotted names (``@mod.deco``) the position
    of the attribute token is returned.

    Args:
        node: The AST expression to locate — typically a decorator expression
            or the exception expression of a ``raise`` statement.

    Returns:
        A ``(line, col)`` tuple in AST coordinates (1-based line, byte-column),
        or ``None`` when the expression has no resolvable name.
    """
    return callee_token_pos(node)


def scip_key(
    pos: tuple[int, int], lines: list[str], encoding: int
) -> tuple[int, int]:
    """Convert an AST position into the ``(line, char)`` key used in ``refs``.

    AST columns are UTF-8 byte offsets; SCIP occurrence positions are counted
    in the document's declared ``position_encoding``. This bridges the two so
    AST-derived positions can be looked up in SCIP-derived reference maps.

    Args:
        pos: A ``(line, col)`` tuple where ``col`` is a UTF-8 byte offset.
        lines: The source file's lines, used to decode the byte prefix.
        encoding: The SCIP ``PositionEncoding`` enum value for the document.

    Returns:
        A ``(line, col)`` tuple with ``col`` expressed in SCIP character units.
    """
    line, col = pos
    if line <= len(lines):
        col = ast_col_to_scip(lines[line - 1], col, encoding)
    return (line, col)


def name_of(symbol: str) -> str:
    """Extract the bare name from a SCIP symbol string.

    Strips trailing ``.``/``#`` markers, descriptor suffixes like ``(+1)``,
    and takes the final path segment after ``/`` or ``#``, unwrapping
    backtick-quoted names.

    Args:
        symbol: A raw SCIP symbol descriptor.

    Returns:
        The unqualified name, or the original symbol when parsing yields
        nothing.
    """
    s = symbol.rstrip(".#")
    s = re.sub(r"\.\(\$?[^)]*\)", "", s)
    s = re.sub(r"\((?:\+\d+)?\)\.?$", "", s)
    part = re.split(r"[/#]", s)[-1]
    part = re.sub(r"^`([^`]+)`$", r"\1", part)
    if ")." in part:
        part = part.rsplit(").", 1)[1]
    return part or symbol


def qualified_name_of(symbol: str) -> str | None:
    """Return ``<module>.<name>`` from a SCIP symbol.

    Matches the ``ExternalFunction.qualified_name`` convention: the module
    segment is backticked when it contains ``/`` or ``-``, so it has to be
    matched as a unit rather than split on separators.

    Args:
        symbol: A raw SCIP symbol descriptor.

    Returns:
        The dotted ``module.name`` string, or ``None`` when the symbol does
        not have the expected ``...<module>/<name>`` shape.
    """
    s = symbol.rstrip(".#")
    s = re.sub(r"\([^)]*\)\.?$", "", s)
    match = re.match(r"^.*`([^`]*)`/([^/`]+)$", s) or re.match(
        r"^.*?([\w.\-]+)/([^/`]+)$", s
    )
    if not match:
        return None
    module, name = match.group(1), match.group(2)
    if not module or not name:
        return None
    return f"{module}.{name}"


def main(
    argv: list[str] | None = None,
    *,
    graph_driver: Any = None,
    scip_index: ScipIndex | None = None,
) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--scip", default=None)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    root = (REPO / args.root).resolve()

    index = scip_index
    if index is None:
        if args.scip is None:
            ap.error("--scip is required without a decoded index")
        from .adapters.scip.decode import PyreflyScipDecoder

        index = PyreflyScipDecoder().decode(Path(args.scip))
    # A pyrefly index can come out internally inconsistent: definitions under
    # one project identity and references under another. Every symbol then
    # looks external, which silently produces plausible but wrong edges.
    require_consistent(index, args.scip or "<scip-index>")

    defs: dict[str, tuple[str, int]] = {}
    refs: dict[str, dict[tuple[int, int], str]] = {}
    for doc in index.documents:
        local = {}
        for occ in doc.occurrences:
            r = list(occ.range)
            if not r:
                continue
            if occ.symbol_roles & 1:
                defs[occ.symbol] = (doc.relative_path, r[0] + 1)
            else:
                local[(r[0] + 1, r[1])] = occ.symbol
        refs[doc.relative_path] = local

    if graph_driver is not None:
        driver = graph_driver
    else:
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(
            os.environ["NEO4J_URI"],
            auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
        )
    with driver.session(database="neo4j") as s:
        classes = {
            (r["path"], r["line"])
            for r in s.run(
                "MATCH (k:Class) WHERE k.path STARTS WITH $p RETURN k.path AS path, k.line_number AS line",
                p=root.as_posix() + "/",
            )
        }
        functions = {
            (r["path"], r["line"])
            for r in s.run(
                "MATCH (f:Function) WHERE f.path STARTS WITH $p RETURN f.path AS path, f.line_number AS line",
                p=root.as_posix() + "/",
            )
        }

    def resolve(symbol: str | None, require_class: bool = False):
        if not symbol:
            return None
        target = defs.get(symbol)
        if target is None:
            name = name_of(symbol)
            # An unresolved name that is not CamelCase is a value, not an
            # exception class (e.g. `raise err`); do not mint a node for it.
            if require_class and not name[:1].isupper():
                return None
            return ("external", name)
        rel_path, line = target
        path = (root / rel_path).as_posix()
        if (path, line) in classes:
            return ("class", path, line)
        if (path, line) in functions:
            return ("function", path, line)
        name = name_of(symbol)
        if require_class and not name[:1].isupper():
            return None
        return ("external", name)

    # pyrefly: ignore[implicit-any-empty-container]
    modules, decorates, raises_edges = [], [], []
    for doc in index.documents:
        path = root / doc.relative_path
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(text)
        except (OSError, SyntaxError):
            continue
        abs_path = path.as_posix()
        lines = text.splitlines()
        enc = doc.position_encoding
        name = module_of(path, root)
        parent = name.rsplit(".", 1)[0] if "." in name else None
        modules.append(
            {
                "name": name,
                "file": abs_path,
                "parent": parent,
                "is_package": path.name == "__init__.py",
                "importable": all(part.isidentifier() for part in name.split(".")),
            }
        )

        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not node.decorator_list:
                    continue
                owner_label = (
                    "Function"
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))  # pyrefly: ignore[missing-attribute]
                    else "Class"
                )
                owner_ok = (abs_path, node.lineno) in (
                    functions if owner_label == "Function" else classes
                )
                if not owner_ok:
                    continue
                for deco in node.decorator_list:
                    pos = expr_position(deco)
                    symbol = (
                        refs.get(doc.relative_path, {}).get(scip_key(pos, lines, enc))
                        if pos
                        else None
                    )
                    target = resolve(symbol)
                    if not target:
                        continue
                    decorates.append(
                        {
                            "owner_label": owner_label,
                            "path": abs_path,
                            "line": node.lineno,
                            "target": target,
                            "deco_line": deco.lineno,
                            "qualified_name": qualified_name_of(symbol)
                            if symbol and target[0] == "external"
                            else None,
                        }
                    )

            # pyrefly: ignore[missing-attribute]
            if isinstance(node, ast.Raise) and node.exc is not None:
                pos = expr_position(node.exc)
                symbol = (
                    refs.get(doc.relative_path, {}).get(scip_key(pos, lines, enc))
                    if pos
                    else None
                )
                target = resolve(symbol, require_class=True)
                if not target:
                    continue
                enclosing = None
                line = pos[0] if pos else 0
                # pyrefly: ignore[missing-attribute]
                for cand in ast.walk(tree):
                    if (
                        # pyrefly: ignore[missing-attribute]
                        isinstance(cand, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and cand.lineno <= line <= (cand.end_lineno or cand.lineno)
                        and (enclosing is None or cand.lineno > enclosing.lineno)
                    ):
                        enclosing = cand
                if enclosing is None:
                    continue
                raises_edges.append(
                    {
                        "path": abs_path,
                        "line": enclosing.lineno,
                        "target": target,
                        "site": line,
                    }
                )

    print(
        f"modules {len(modules)}  decorators {len(decorates)}  raises {len(raises_edges)}"
    )
    unknown = [
        (r["path"], r["line"])
        for r in decorates + raises_edges
        if (r["path"], r["line"]) not in functions | classes
    ]
    if unknown:
        print(
            f"  owners missing from graph: {len(set(unknown))}  e.g. {sorted(set(unknown))[:3]}"
        )
    if not args.write:
        if graph_driver is None:
            driver.close()
        return 0

    # pyrefly: ignore[implicit-any-type-argument]
    def collapse(rows: list[dict]) -> list[dict]:
        """One edge per (owner, target): repeated raises on one pair keep their sites."""
        # pyrefly: ignore[implicit-any-type-argument]
        merged: dict[tuple, dict] = {}
        for row in rows:
            key = (row["path"], row["line"], row["target"], row.get("qualified_name"))
            item = merged.get(key)
            if item is None:
                item = dict(row)
                item["lines"] = [row.pop("site")]
                merged[key] = item
            else:
                item["lines"].append(row.pop("site"))
        for item in merged.values():
            item["count"] = len(item["lines"])
        return list(merged.values())

    for row in decorates:
        row["site"] = row.pop("deco_line")
    deco_rows = collapse(decorates)
    raise_rows = collapse(raises_edges)

    with driver.session(database="neo4j") as s:
        # DECORATED_BY/RAISES are fully re-derived below; delete this root's
        # prior edges (owner path is the file containing the def) so changed
        # resolutions leave nothing stale. Scoped — other roots keep theirs.
        s.run(
            """
            MATCH (o)-[r:DECORATED_BY]->()
            WHERE o.path STARTS WITH $root AND (o:Function OR o:Class)
            DELETE r
            """,
            root=root.as_posix() + "/",
        ).consume()
        s.run(
            """
            MATCH (f:Function)-[r:RAISES]->()
            WHERE f.path STARTS WITH $root
            DELETE r
            """,
            root=root.as_posix() + "/",
        ).consume()
        # Module->File CONTAINS is re-derived from this root's files; scope
        # the delete by the file endpoint's path.
        s.run(
            """
            MATCH (m:Module)-[r:CONTAINS]->(f:File)
            WHERE f.path STARTS WITH $root
            DELETE r
            """,
            root=root.as_posix() + "/",
        ).consume()
        s.run(
            """
            UNWIND $rows AS row
            MERGE (m:Module {name: row.name})
            SET m.is_package = row.is_package, m.importable = row.importable
            WITH m, row
            MATCH (f:File {path: row.file})
            MERGE (m)-[:CONTAINS]->(f)
        """,
            rows=modules,
        ).consume()

        # Parent modules that own no file still need the same properties the
        # file-backed ones get, or they sit in the graph with nulls forever.
        parents = sorted({r["parent"] for r in modules if r["parent"]})
        s.run(
            """
            UNWIND $rows AS row
            MERGE (m:Module {name: row.name})
            SET m.is_package = coalesce(m.is_package, true),
                m.importable = coalesce(m.importable, row.importable)
        """,
            rows=[
                {
                    "name": name,
                    "importable": all(part.isidentifier() for part in name.split(".")),
                }
                for name in parents
            ],
        ).consume()
        s.run(
            """
            UNWIND $rows AS row
            WITH row WHERE row.parent IS NOT NULL
            MATCH (p:Module {name: row.parent})
            MATCH (m:Module {name: row.name})
            MERGE (p)-[:CONTAINS]->(m)
        """,
            rows=modules,
        ).consume()

        in_repo = [d for d in deco_rows if d["target"][0] in ("class", "function")]
        external = [d for d in deco_rows if d["target"][0] == "external"]
        written = 0
        for label in ("Function", "Class"):
            rows = [d for d in in_repo if d["owner_label"] == label]
            if not rows:
                continue
            for i in range(0, len(rows), 500):
                # pyrefly: ignore[unsupported-operation]
                written += s.run(
                    # pyrefly: ignore[bad-argument-type]
                    f"""
                    UNWIND $rows AS row
                    MATCH (o:{label} {{path: row.path, line_number: row.line}})
                    MATCH (t {{path: row.target[1], line_number: row.target[2]}})
                    MERGE (o)-[r:DECORATED_BY]->(t)
                    SET r.source = 'pyrefly-scip+ast', r.count = row.count, r.lines = row.lines
                    RETURN count(r) AS n
                """,
                    rows=rows[i : i + 500],
                ).single()["n"]
        external_qn = [d for d in external if d["qualified_name"]]
        external_bare = [d for d in external if not d["qualified_name"]]
        for i in range(0, len(external_qn), 500):
            rows = external_qn[i : i + 500]
            # pyrefly: ignore[unsupported-operation]
            written += s.run(
                """
                UNWIND $rows AS row
                MERGE (t:ExternalFunction {qualified_name: row.qualified_name})
                SET t.name = row.target[1]
                WITH row, t
                MATCH (o) WHERE o.path = row.path AND o.line_number = row.line
                      AND (o:Function OR o:Class)
                MERGE (o)-[r:DECORATED_BY]->(t)
                SET r.source = 'pyrefly-scip+ast', r.count = row.count, r.lines = row.lines
                RETURN count(r) AS n
            """,
                rows=rows,
            ).single()["n"]
        for i in range(0, len(external_bare), 500):
            rows = external_bare[i : i + 500]
            # pyrefly: ignore[unsupported-operation]
            written += s.run(
                """
                UNWIND $rows AS row
                MERGE (t:ExternalFunction {name: row.target[1]})
                WITH row, t
                MATCH (o) WHERE o.path = row.path AND o.line_number = row.line
                      AND (o:Function OR o:Class)
                MERGE (o)-[r:DECORATED_BY]->(t)
                SET r.source = 'pyrefly-scip+ast', r.count = row.count, r.lines = row.lines
                RETURN count(r) AS n
            """,
                rows=rows,
            ).single()["n"]
        print(f"  decorated_by written {written}/{len(deco_rows)}")

        in_repo_r = [r for r in raise_rows if r["target"][0] == "class"]
        ext_r = [r for r in raise_rows if r["target"][0] != "class"]
        written = 0
        for i in range(0, len(in_repo_r), 500):
            # pyrefly: ignore[unsupported-operation]
            written += s.run(
                """
                UNWIND $rows AS row
                MATCH (f:Function {path: row.path, line_number: row.line})
                MATCH (k:Class {path: row.target[1], line_number: row.target[2]})
                MERGE (f)-[r:RAISES]->(k)
                SET r.source = 'pyrefly-scip+ast', r.count = row.count, r.lines = row.lines
                RETURN count(r) AS n
            """,
                rows=in_repo_r[i : i + 500],
            ).single()["n"]
        for i in range(0, len(ext_r), 500):
            rows = ext_r[i : i + 500]
            # pyrefly: ignore[unsupported-operation]
            written += s.run(
                """
                UNWIND $rows AS row
                MERGE (k:ExternalClass {name: row.target[1]})
                WITH row, k
                MATCH (f:Function {path: row.path, line_number: row.line})
                MERGE (f)-[r:RAISES]->(k)
                SET r.source = 'pyrefly-scip+ast', r.count = row.count, r.lines = row.lines
                RETURN count(r) AS n
            """,
                rows=rows,
            ).single()["n"]
        print(f"  raises written {written}/{len(raise_rows)}")

        stats = s.run("""
            MATCH (m:Module)-[:CONTAINS]->(:File) WITH count(*) AS module_links
            MATCH (m:Module)-[:CONTAINS]->(:Module) WITH module_links, count(*) AS module_children
            MATCH ()-[d:DECORATED_BY]->() WITH module_links, module_children, count(d) AS decorates
            MATCH ()-[x:RAISES]->() RETURN module_links, module_children, decorates, count(x) AS raises
        """).single()
        # pyrefly: ignore[no-matching-overload]
        print(dict(stats) if stats is not None else "No combined structure counts")

        # Class -> method membership and overrides are graph-wide derivations, not
        # per-root ones: they pair nodes that share a path or an INHERITS chain.
        # Kept here so the structural pass is reproducible from one file.
        # DECLARES/OVERRIDES are full graph-wide recomputes (they pair nodes
        # that already exist, regardless of which root wrote them), so the
        # prior sets are cleared before re-deriving — otherwise a moved or
        # renamed member leaves its old edge behind.
        s.run("MATCH ()-[r:DECLARES]->() DELETE r").consume()
        s.run("MATCH ()-[r:OVERRIDES]->() DELETE r").consume()
        # pyrefly: ignore[unsupported-operation]
        declares = s.run("""
            MATCH (k:Class), (f:Function)
            WHERE f.path = k.path
              AND f.line_number >= k.line_number
              AND f.line_number <= coalesce(k.end_line, k.line_number)
            WITH f, k ORDER BY k.line_number DESC
            WITH f, collect(k)[0] AS k
            WHERE NOT EXISTS {
                MATCH (outer:Function)
                WHERE outer.path = f.path AND outer <> f
                  AND outer.line_number < f.line_number
                  AND coalesce(outer.end_line, outer.line_number) >= f.line_number
            }
            MERGE (k)-[r:DECLARES]->(f)
            SET r.source = 'ast-span'
            RETURN count(r) AS n
        """).single()["n"]
        # OVERRIDES is name-shadowing along an INHERITS chain — signature is
        # not part of the relation (a subclass may widen/narrow freely).
        # `sig_compatible` records whether params/arity also match, as a
        # Liskov-style annotation rather than a filter.
        # pyrefly: ignore[unsupported-operation]
        overrides = s.run("""
            MATCH (child:Class)-[:INHERITS*1..10]->(ancestor:Class)
            MATCH (child)-[:DECLARES]->(m:Function)
            MATCH (ancestor)-[:DECLARES]->(p:Function)
            WHERE m.name = p.name
            MERGE (m)-[r:OVERRIDES]->(p)
            SET r.source = 'inherits+declares+signature',
                r.sig_compatible = (m.arity = p.arity AND m.params = p.params)
            RETURN count(r) AS n
        """).single()["n"]
        # External ancestors: the parent's methods live as ExternalFunction
        # nodes named <external-class-qn>.<method>; match by qualified_name.
        # pyrefly: ignore[unsupported-operation]
        overrides_ext = s.run("""
            MATCH (child:Class)-[:INHERITS]->(e:ExternalClass)
            WHERE e.qualified_name IS NOT NULL
            MATCH (child)-[:DECLARES]->(m:Function)
            MATCH (x:ExternalFunction)
            WHERE x.qualified_name = e.qualified_name + '.' + m.name
            MERGE (m)-[r:OVERRIDES]->(x)
            SET r.source = 'inherits+external-signature',
                r.sig_compatible = coalesce(x.arity, -1) = coalesce(m.arity, -2)
            RETURN count(r) AS n
        """).single()["n"]
        print(f"  declares {declares}  overrides {overrides} + {overrides_ext} external")
        registers, dispatches = derive_dispatch(s, root)
        print(f"  registered_in {registers}  dispatches_to {dispatches}")
    if graph_driver is None:
        driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
