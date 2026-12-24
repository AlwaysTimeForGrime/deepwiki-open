"""Generate the Aura Data API SDL from the live graph.

Aura pins the Data API schema at creation and refuses queries for labels it does
not know about, so the SDL in this directory has to be regenerated and pasted
into *Data API -> Edit Schema* whenever the graph gains a node label, a scalar or
a relationship. Doing that by hand is how `Module` and `RAISES` were missing.

Output conventions are the console's own, so the file can be pasted back without
editing: tab indent, every field of a node type sorted by name, relationship
properties grouped into `<Relationship>Properties` types, and a field name built
the way @neo4j/graphql builds it (`callsFunctions`, `functionsCalls`).

    python -m cerberus_bench.reflex.datapi --out cerberus_bench/reflex/datapi.graphql
"""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .cypher.idents import safe_cypher_ident
from .ports.cypher.session import QuerySession

#: Maps Neo4j ``valueType`` names to GraphQL scalar names. ``LIST`` is resolved
#: separately because the SDL type is built from the element type.
SCALAR = {
    "INTEGER": "Int",
    "FLOAT": "Float",
    "BOOLEAN": "Boolean",
    "STRING": "String",
    "LIST": None,  # handled by list element type below
}

#: Overrides for relationship field names whose natural plural differs from
#: ``label.lower() + "s"`` in the console's convention.
PLURAL = {
    "Function": "functions",
    "Class": "classes",
    "Chunk": "chunks",
    "File": "files",
    "Variable": "variables",
    "Module": "modules",
    "Repository": "repositories",
    "ExternalFunction": "externalFunctions",
    "ExternalClass": "externalClasses",
}

# Vector properties are large and never selected through the Data API; exposing
# them only makes the schema harder to read.
SKIP = {"graphEmbedding", "node2vec", "embedding"}


def camel(name: str) -> str:
    """Convert a ``SCREAMING_SNAKE_CASE`` relationship type to camelCase.

    Args:
        name: The Neo4j relationship type, e.g. ``CALLS_FUNCTION``.

    Returns:
        The lower-camelCase field name, e.g. ``callsFunction``.
    """
    parts = name.lower().split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def pascal(name: str) -> str:
    """Convert a ``SCREAMING_SNAKE_CASE`` relationship type to PascalCase.

    Args:
        name: The Neo4j relationship type, e.g. ``CALLS_FUNCTION``.

    Returns:
        The PascalCase name, e.g. ``CallsFunction``.
    """
    return "".join(p.capitalize() for p in name.lower().split("_"))


def plural(label: str) -> str:
    """Return the plural form of a node label for incoming relationship fields.

    Args:
        label: The Neo4j node label, e.g. ``Function``.

    Returns:
        The plural form, e.g. ``functions``.
    """
    if label in PLURAL:
        return PLURAL[label]
    return label.lower() + "s"


def pascal_plural(label: str) -> str:
    """`Functions` — the target half of an outgoing relationship field name.

    Args:
        label: The Neo4j node label of the relationship target.

    Returns:
        The PascalCase plural label, e.g. ``Functions``.
    """
    p = plural(label)
    return p[:1].upper() + p[1:]


def scalar_and_nullable(
    types: list[str], elem: str | None = None
) -> tuple[str | None, bool]:
    """SDL type and whether the property is present on every node of the label.

    `elem` is the sampled element type for lists: Neo4j reports `LIST<NOTHING>`
    for an empty list, which says nothing about what the list holds.

    Args:
        types: Distinct ``valueType`` results collected for the property.
        elem: Sampled element ``valueType`` for ``LIST<NOTHING>`` cases.

    Returns:
        A tuple of the GraphQL type string (``None`` when unmapped) and a
        boolean that is ``True`` when no sampled value was ``NULL``.
    """
    base = [t.replace(" NOT NULL", "") for t in types if t != "NULL"]
    if not base:
        return None, False
    t = base[0]
    if t.startswith("LIST<"):
        inner_raw = t[5:-1]
        inner_nonnull = inner_raw.endswith(" NOT NULL")
        inner = inner_raw.replace(" NOT NULL", "")
        if inner == "NOTHING":
            # An empty list says nothing about its elements; a sampled element
            # gives the type but not its nullability, so stay conservative.
            inner = (elem or "STRING").replace(" NOT NULL", "")
            inner_nonnull = False
        mapped = SCALAR.get(inner) or inner.capitalize()
        bang = "!" if inner_nonnull else ""
        return f"[{mapped}{bang}]", "NULL" not in types
    return SCALAR.get(t), "NULL" not in types


def sample_list_element(session: QuerySession, label: str, key: str) -> str | None:
    """Sample the element ``valueType`` of a non-empty list property.

    Args:
        session: An open Neo4j driver session.
        label: The node label owning the property.
        key: The property key.

    Returns:
        The ``valueType`` of the first element, or ``None`` if every list on
        the label is empty.
    """
    safe_label = safe_cypher_ident(label)
    safe_key = safe_cypher_ident(key)
    row = session.run(f"""
        MATCH (n:`{safe_label}`) WHERE size(n.`{safe_key}`) > 0
        RETURN valueType(n.`{safe_key}`[0]) AS t
        ORDER BY coalesce(n.path, n.qualified_name, n.name, '')
        LIMIT 1
    """).single()
    return row["t"] if row else None


def read_graph(
    session: QuerySession,
) -> tuple[
    dict[str, dict[str, tuple[str, bool]]],
    list[dict[str, Any]],
    dict[str, dict[str, tuple[str, bool]]],
    list[str],
    list[str],
]:
    """Read node properties, relationships, and relationship properties.

    Args:
        session: An open Neo4j driver session.

    Returns:
        A tuple of ``(node_props, relationships, rel_props, untyped,
        unmapped)`` where ``node_props`` and ``rel_props`` map label/type and
        property key to ``(graphql_type, is_nonnull)`` pairs, ``relationships``
        is a list of relationship summary records, and ``untyped`` /
        ``unmapped`` collect properties that could not be typed.
    """
    node_props: dict[str, dict[str, tuple[str, bool]]] = defaultdict(dict)
    untyped: list[str] = []
    unmapped: list[str] = []
    for row in session.run("MATCH (n) UNWIND labels(n) AS label RETURN DISTINCT label"):
        label = safe_cypher_ident(str(row["label"]))
        total_rec = session.run(f"MATCH (n:`{label}`) RETURN count(n) AS t").single()
        total = int(total_rec["t"]) if total_rec is not None else 0
        if not total:
            continue
        for r in session.run(f"""
            MATCH (n:`{label}`) UNWIND keys(n) AS k
            RETURN k, collect(DISTINCT valueType(n[k])) AS types, count(*) AS present
        """):
            if r["k"] in SKIP:
                continue
            elem = None
            if any(t.startswith("LIST<NOTHING") for t in r["types"]):
                elem = sample_list_element(session, label, r["k"])
                if elem is None:
                    untyped.append(f"{label}.{r['k']}")
                    continue
            scalar, full = scalar_and_nullable(r["types"], elem)
            if scalar:
                node_props[label][r["k"]] = (scalar, full and r["present"] == total)
            else:
                unmapped.append(f"{label}.{r['k']}")

    relationships = [
        dict(r)
        for r in session.run("""
        MATCH (a)-[r]->(b)
        RETURN type(r) AS rel, labels(a)[0] AS from_label, labels(b)[0] AS to_label,
               count(*) AS n
    """)
    ]
    relationship_totals: dict[str, int] = defaultdict(int)
    for row in relationships:
        relationship_totals[row["rel"]] += row["n"]

    rel_props: dict[str, dict[str, tuple[str, bool]]] = defaultdict(dict)
    for r in session.run("""
        MATCH ()-[r]->() UNWIND keys(r) AS k
        RETURN type(r) AS rel, k, collect(DISTINCT valueType(r[k])) AS types,
               count(*) AS present
    """):
        scalar, full = scalar_and_nullable(r["types"])
        if scalar:
            rel = r["rel"]
            rel_props[rel][r["k"]] = (scalar, full and r["present"] == relationship_totals[rel])
        else:
            unmapped.append(f"{r['rel']}.{r['k']}")
    return node_props, relationships, rel_props, untyped, unmapped


def build_sdl(
    node_props: dict[str, dict[str, tuple[str, bool]]],
    relationships: list[dict[str, Any]],
    rel_props: dict[str, dict[str, tuple[str, bool]]],
) -> str:
    """Assemble the Data API SDL document from the collected graph data.

    Args:
        node_props: Mapping of node label to property ``(type, nonnull)``
            pairs.
        relationships: Relationship summary records with ``rel``,
            ``from_label``, ``to_label`` and ``n`` keys.
        rel_props: Mapping of relationship type to property ``(type,
            nonnull)`` pairs.

    Returns:
        The complete SDL text, ready to paste into the Aura console.
    """
    known = set(node_props)
    fields: dict[str, list[str]] = defaultdict(list)

    for r in relationships:
        rel, a, b = r["rel"], r["from_label"], r["to_label"]
        if a not in known or b not in known:
            continue
        if r["n"] == 0:
            continue
        props = f', properties: "{pascal(rel)}Properties"' if rel_props.get(rel) else ""
        fields[a].append(
            f"\t{camel(rel)}{pascal_plural(b)}: [{b}!]! "
            f'@relationship(type: "{rel}", direction: OUT{props})'
        )
        fields[b].append(
            f"\t{plural(a)}{pascal(rel)}: [{a}!]! "
            f'@relationship(type: "{rel}", direction: IN{props})'
        )

    blocks: list[tuple[str, list[str]]] = []
    for rel in sorted(rel_props):
        if not rel_props[rel]:
            continue
        body = [f"type {pascal(rel)}Properties @relationshipProperties {{"]
        for name, (scalar, full) in sorted(rel_props[rel].items()):
            body.append(f"\t{name}: {scalar}{'!' if full else ''}")
        body.append("}")
        blocks.append((f"{pascal(rel)}Properties", body))

    for label in sorted(node_props):
        body = [f"type {label} @node {{"]
        fields_block = sorted(set(fields[label]))
        fields_block += [
            f"\t{name}: {scalar}{'!' if full else ''}"
            for name, (scalar, full) in sorted(node_props[label].items())
        ]
        body.extend(sorted(fields_block))
        body.append("}")
        blocks.append((label, body))

    lines = [
        "# Generated from the live graph by cerberus_bench.reflex.datapi.",
        "# Paste into Aura -> Data API -> Edit Schema, then regenerate this file.",
        "",
    ]
    for _, body in sorted(blocks):
        lines.extend(body)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    """Parse ``--out``/``--print`` args, read the live graph, and write the SDL.

    Returns:
        Process exit code (``0`` on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--print", dest="show", action="store_true")
    args = ap.parse_args()

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as session:
        node_props, relationships, rel_props, untyped, unmapped = read_graph(session)
    driver.close()

    sdl = build_sdl(node_props, relationships, rel_props)
    Path(args.out).write_text(sdl, encoding="utf-8")
    print(
        json.dumps(
            {
                "labels": sorted(node_props),
                "relationship_property_types": sorted(
                    k for k, v in rel_props.items() if v
                ),
                "untyped_empty_lists": untyped,
                "unmapped_scalar_types": unmapped,
                "lines": sdl.count("\n"),
            },
            indent=1,
        )
    )
    if args.show:
        print(sdl)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
