"""Seed the working graph from a validated SCIP domain index."""

from __future__ import annotations

from pathlib import Path
from types import MappingProxyType

from ...model.graph.records import (
    Edge,
    EdgeKey,
    Node,
    NodeKey,
    external_key,
    file_key,
    repo_key,
    symbol_key,
)
from ...model.scip.index import ScipIndex
from ...helpers import nodes as nodes_mod
from .working_graph import GraphView


def seed_view(index: ScipIndex, root: Path) -> GraphView:
    """Build Repository/File/symbol nodes and CONTAINS edges from SCIP."""
    rows, file_map = nodes_mod.extract_nodes(index, root)
    nodes: dict[NodeKey, Node] = {}
    edges: dict[EdgeKey, Edge] = {}
    root_posix = root.as_posix()

    repo = repo_key(root_posix)
    nodes[repo] = Node(
        frozenset({"Repository"}),
        MappingProxyType(
            {"path": root_posix, "name": root.name, "is_dependency": False}
        ),
    )
    for abspath, rel in file_map.items():
        fk = file_key(abspath)
        nodes[fk] = Node(
            frozenset({"File"}),
            MappingProxyType(
                {
                    "path": abspath,
                    "name": Path(abspath).name,
                    "relative_path": rel,
                    "language": "python",
                    "is_dependency": False,
                }
            ),
        )
        edges[("CONTAINS", repo, fk)] = Edge(
            "CONTAINS", repo, fk, MappingProxyType({})
        )

    for row in rows:
        rel = row["path"].removeprefix(root_posix + "/")
        key = symbol_key(
            row["label"], row["name"], row["path"], row["line"], row["occ"]
        )
        nodes[key] = Node(
            frozenset({row["label"]}),
            MappingProxyType(
                {
                    "name": row["name"],
                    "path": row["path"],
                    "line_number": row["line"],
                    "end_line": row["end_line"],
                    "occurrence_index": row["occ"],
                    "lang": "python",
                    "is_dependency": False,
                    "relative_path": rel,
                }
            ),
        )
        fk = file_key(row["path"])
        edges[("CONTAINS", fk, key)] = Edge(
            "CONTAINS", fk, key, MappingProxyType({})
        )
    return GraphView.from_records(nodes, edges)


__all__ = ["seed_view"]
