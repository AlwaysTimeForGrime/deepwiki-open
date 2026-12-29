"""Derive Chunk nodes, CONTAINS links, CHUNK_OF spans, and coverage scores.

Graph-native port of the ``chunks`` Cypher writer. It reuses the bench's
``CastChunker`` and the shared source discovery/reading helpers, then joins
over graph identities instead of ``MATCH``/``MERGE`` statements:

- Chunk nodes are keyed ``("Chunk", path, chunk_index)`` and carry the same
  properties the Cypher ``SET`` wrote, including ``relative_path``.
- Stale chunk keys are detach-deleted only for files actually rechunked under
  the selected root, matching the legacy ``path IN $files`` scoping.
- ``CHUNK_OF`` link deletion stays root-scoped on the chunk side while link
  creation and coverage scoring consider every Chunk/Function pair in the
  graph, preserving the legacy asymmetry.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, override

from cerberus_bench.chunking import CastChunker
from cerberus_bench.models import SourceFile
from cerberus_bench.reflex.helpers import chunks as chunks_mod
from cerberus_bench.reflex.helpers.chunks import (
    ChunkEdgeRow,
    ChunkScoreRow,
    ChunkSpanRow,
    ChunkWriteRow,
)
from cerberus_bench.reflex.helpers.sources import iter_python_files, read_python_source
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    Op,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import EdgeKey, NodeKey, PropertyValue
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol, Stage


def _int_prop(props: Mapping[str, PropertyValue], name: str) -> int:
    """Return a required integer property, rejecting other stored types."""
    value = props.get(name)
    if type(value) is not int:
        raise ValueError(f"expected integer property {name!r}, got {value!r}")
    return value


def _opt_int_prop(props: Mapping[str, PropertyValue], name: str) -> int | None:
    """Return an optional integer property, rejecting other stored types."""
    value = props.get(name)
    if value is None or type(value) is int:
        return value
    raise ValueError(f"expected integer property {name!r}, got {value!r}")


def _chunk_key(path: str, index: int) -> NodeKey:
    return ("Chunk", path, index)


class DeriveChunks(Stage):
    """Port of ``chunks.main --write`` as a graph-native stage."""

    manifest = StageManifest(
        name="chunks",
        needs=frozenset({"seed", "spans"}),
        produces=frozenset({"chunks"}),
        writes=frozenset(
            {
                WriteClaim.for_node("Chunk"),
                WriteClaim.for_edge("CONTAINS"),
                WriteClaim.for_edge("CHUNK_OF"),
            }
        ),
        meta_keys=frozenset({"chunks"}),
    )

    def __init__(self, *, budget: int = 800) -> None:
        self._chunker = CastChunker(budget=budget)

    @override
    def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
        root_posix = context.root.as_posix()
        root_prefix = root_posix + "/"

        # Same row derivation as the legacy writer: every ``.py`` file under
        # the root is chunked; ``paths`` scopes the stale-key delete to files
        # actually read this run.
        rows: list[ChunkWriteRow] = []
        paths: set[str] = set()
        files = 0
        for path in iter_python_files(context.root):
            text = read_python_source(path)
            src = SourceFile(
                path=path.as_posix(),
                text=text,
                line_count=text.count("\n") + 1,
                language="python",
            )
            chunks = self._chunker.chunk(src)
            files += 1
            paths.add(path.as_posix())
            for index, chunk in enumerate(chunks):
                rows.append(
                    {
                        "path": path.as_posix(),
                        "index": index,
                        "start": chunk.start_line,
                        "end": chunk.end_line,
                        "variant": chunk.variant,
                        "text": chunk.text,
                    }
                )

        nodes = graph.nodes()
        edges = graph.edges()

        file_by_path: dict[str, NodeKey] = {}
        chunk_by_identity: dict[tuple[str, int], NodeKey] = {}
        chunk_path_by_key: dict[NodeKey, str] = {}
        functions: list[tuple[NodeKey, Any, Any, Any]] = []
        for key, node in nodes.items():
            props = node.props
            if "File" in node.labels:
                file_path = props.get("path")
                if isinstance(file_path, str):
                    file_by_path[file_path] = key
            if "Chunk" in node.labels:
                chunk_path = props.get("path")
                chunk_index = props.get("chunk_index")
                if isinstance(chunk_path, str):
                    chunk_path_by_key[key] = chunk_path
                    if type(chunk_index) is int:
                        chunk_by_identity[(chunk_path, chunk_index)] = key
            if "Function" in node.labels:
                functions.append(
                    (
                        key,
                        props.get("path"),
                        props.get("line_number"),
                        props.get("end_line"),
                    )
                )

        contains_by_pair: dict[tuple[NodeKey, NodeKey], list[EdgeKey]] = {}
        chunk_of_by_pair: dict[tuple[NodeKey, NodeKey], list[EdgeKey]] = {}
        for edge_key, edge in edges.items():
            if edge.type == "CONTAINS":
                contains_by_pair.setdefault((edge.start, edge.end), []).append(
                    edge_key
                )
            elif edge.type == "CHUNK_OF":
                chunk_of_by_pair.setdefault((edge.start, edge.end), []).append(
                    edge_key
                )
        for edge_list in contains_by_pair.values():
            edge_list.sort(key=repr)
        for edge_list in chunk_of_by_pair.values():
            edge_list.sort(key=repr)

        fresh_keys = {(row["path"], row["index"]) for row in rows}
        # Reconcile stale chunk keys: only chunks under this root whose file
        # was rechunked this run and whose (path, index) is not fresh. Chunk
        # nodes missing path/chunk_index cannot be matched by the legacy
        # predicate and are preserved.
        stale_keys = sorted(
            (
                key
                for (path, index), key in chunk_by_identity.items()
                if path.startswith(root_prefix)
                and path in paths
                and (path, index) not in fresh_keys
            ),
            key=repr,
        )
        stale_set = frozenset(stale_keys)

        ops: list[Op] = []
        written = 0
        # Post-state chunk spans: retained chunks keep their stored props,
        # rechunked files get the freshly derived spans (MERGE SET semantics).
        effective: dict[NodeKey, dict[str, Any]] = {}
        for (path, index), key in chunk_by_identity.items():
            if key in stale_set:
                continue
            node = nodes[key]
            effective[key] = {
                "path": path,
                "index": index,
                "start": node.props.get("start_line"),
                "end": node.props.get("end_line"),
            }

        for row in rows:
            file_key = file_by_path.get(row["path"])
            if file_key is None:
                continue
            chunk_key = chunk_by_identity.get(
                (row["path"], row["index"]), _chunk_key(row["path"], row["index"])
            )
            written += 1
            ops.append(
                UpsertNode(
                    chunk_key,
                    frozenset({"Chunk"}),
                    {
                        "path": row["path"],
                        "chunk_index": row["index"],
                        "start_line": row["start"],
                        "end_line": row["end"],
                        "variant": row["variant"],
                        "text": row["text"],
                        "relative_path": row["path"][len(root_posix) + 1 :],
                    },
                )
            )
            existing_contains = contains_by_pair.get((file_key, chunk_key))
            if existing_contains:
                continue
            ops.append(
                UpsertEdge(
                    ("CONTAINS", file_key, chunk_key, 0),
                    "CONTAINS",
                    file_key,
                    chunk_key,
                    {},
                )
            )
        for row in rows:
            if file_by_path.get(row["path"]) is None:
                continue
            chunk_key = chunk_by_identity.get(
                (row["path"], row["index"]),
                _chunk_key(row["path"], row["index"]),
            )
            effective[chunk_key] = {
                "path": row["path"],
                "index": row["index"],
                "start": row["start"],
                "end": row["end"],
            }

        for key in stale_keys:
            ops.append(DeleteNode(key))

        # Link deletion is root-scoped on the chunk side only; link creation
        # and scoring below run over the whole graph.
        root_chunk_keys = frozenset(
            key
            for key, path in chunk_path_by_key.items()
            if path.startswith(root_prefix)
        )
        ops.append(DeleteEdges("CHUNK_OF", {}, start_in=root_chunk_keys))

        links = 0
        new_link_rows: list[ChunkEdgeRow] = []
        pairs: list[tuple[NodeKey, NodeKey, int]] = []
        for chunk_key, chunk in effective.items():
            c_path = chunk["path"]
            for function_key, f_path, f_first, f_last in functions:
                if f_path != c_path:
                    continue
                if (
                    chunk["start"] is None
                    or chunk["end"] is None
                    or f_first is None
                    or f_last is None
                ):
                    continue
                overlap = (
                    min(chunk["end"], f_last) - max(chunk["start"], f_first) + 1
                )
                if overlap <= 0:
                    continue
                pairs.append((chunk_key, function_key, overlap))
        def _pair_key(pair: tuple[NodeKey, NodeKey, int]) -> tuple[str, str]:
            return (repr(pair[0]), repr(pair[1]))

        pairs.sort(key=_pair_key)
        for chunk_key, function_key, overlap in pairs:
            existing: list[EdgeKey] = (
                []
                if chunk_key in root_chunk_keys
                else chunk_of_by_pair.get((chunk_key, function_key), [])
            )
            if existing:
                edge_key = existing[0]
            else:
                edge_key = ("CHUNK_OF", chunk_key, function_key, 0)
            ops.append(
                UpsertEdge(
                    edge_key,
                    "CHUNK_OF",
                    chunk_key,
                    function_key,
                    {"overlap_lines": overlap},
                )
            )
            links += 1
            if not existing:
                function_node = nodes[function_key]
                new_link_rows.append(
                    {
                        "path": effective[chunk_key]["path"],
                        "index": effective[chunk_key]["index"],
                        "fl": _int_prop(function_node.props, "line_number"),
                        "fe": _opt_int_prop(function_node.props, "end_line"),
                    }
                )

        # Coverage scoring runs over the whole post-state graph: every Chunk
        # node and every surviving/created CHUNK_OF edge into a Function.
        chunk_rows: list[ChunkSpanRow] = [
            {
                "path": chunk["path"],
                "index": chunk["index"],
                "start": chunk["start"],
                "end": chunk["end"],
            }
            for chunk in effective.values()
        ]
        edge_rows: list[ChunkEdgeRow] = []
        for edge in edges.values():
            if edge.type != "CHUNK_OF":
                continue
            if edge.start not in effective or edge.start in root_chunk_keys:
                continue
            function_node = nodes.get(edge.end)
            if function_node is None or "Function" not in function_node.labels:
                continue
            chunk = effective[edge.start]
            edge_rows.append(
                {
                    "path": chunk["path"],
                    "index": chunk["index"],
                    "fl": _int_prop(function_node.props, "line_number"),
                    "fe": _opt_int_prop(function_node.props, "end_line"),
                }
            )
        edge_rows.extend(new_link_rows)

        scored = chunks_mod.score_coverage(chunk_rows, edge_rows)
        key_by_identity = {
            (chunk["path"], chunk["index"]): key
            for key, chunk in effective.items()
        }
        def _scored_key(row: ChunkScoreRow) -> tuple[str, int]:
            return (row["path"], row["index"])

        for row in sorted(scored, key=_scored_key):
            chunk_key = key_by_identity.get((row["path"], row["index"]))
            if chunk_key is None:
                continue
            for prop, value in (
                ("function_lines", row["function_lines"]),
                ("purity", row["purity"]),
                ("budget_unit", "non_whitespace_chars"),
            ):
                ops.append(SetProp(chunk_key, prop, value))

        return StageResult(
            ops=tuple(ops),
            meta={
                "chunks": {
                    "files": files,
                    "rows": len(rows),
                    "written": written,
                    "deleted": len(stale_keys),
                    "links": links,
                    "scored": len(scored),
                }
            },
        )


__all__ = ["DeriveChunks"]
