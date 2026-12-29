"""Inspect a node's neighborhood in a published Reflex snapshot."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, assert_never

from ..adapters.relate.store import RelateStore
from ..app.exploration.symbols import (
    AmbiguousSymbolLookup,
    MissingSymbolLookup,
    SymbolCandidate,
    UniqueSymbolLookup,
    find_symbols,
)
from ..app.exploration.traversal import traverse
from ..model.graph.records import NodeKey
from ..ports.graph.reader import GraphReader
from ..ports.graph.store import GraphStore, GraphStoreError

from ._common import open_snapshot


def _primary_label(candidate: SymbolCandidate) -> str:
    labels = sorted(candidate.labels)
    return labels[0] if labels else ""


def _describe_node(graph: GraphReader, key: NodeKey) -> str:
    node = graph.node(key)
    if node is None:
        return str(key)
    props = node.props
    display: str | None = None
    for field in ("name", "qualified_name", "path"):
        value = props.get(field)
        if isinstance(value, str) and value:
            display = value
            break
    if display is None:
        display = str(key)
    raw_path = props.get("path")
    path = raw_path if isinstance(raw_path, str) and raw_path else None
    line = props.get("line_number")
    location = f"{path}:{line}" if path and line is not None else path
    if location and location != display:
        return f"{display}  ({location})"
    return display


def _format_props(props: dict[str, Any]) -> str:
    return ", ".join(
        f"{key}={value}"
        for key, value in sorted(props.items())
        if value is not None
    )


def _parse_types(values: list[str] | None) -> frozenset[str] | None:
    if not values:
        return None
    parsed: set[str] = set()
    for value in values:
        for part in value.split(","):
            part = part.strip()
            if part:
                parsed.add(part)
    return frozenset(parsed) if parsed else None


def main(
    argv: list[str] | None = None,
    *,
    graph_store: GraphStore | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path, help="published .rl snapshot")
    parser.add_argument("term", help="name/path/qualified_name substring")
    parser.add_argument("--label", default=None, help="restrict to node label")
    parser.add_argument("--external", action="store_true", help="search external nodes")
    parser.add_argument(
        "--depth", type=int, default=1, help="hops for traversal and label counts"
    )
    parser.add_argument(
        "--direction",
        choices=("out", "in", "both"),
        default="both",
        help="relationship traversal direction (default both)",
    )
    parser.add_argument(
        "--type",
        dest="types",
        action="append",
        default=None,
        help="restrict to relationship type (repeatable or comma-separated)",
    )
    args = parser.parse_args(argv)

    store = graph_store if graph_store is not None else RelateStore()
    try:
        reader = open_snapshot(store, args.base)
    except GraphStoreError as exc:
        print(f"error: {exc}")
        return 1

    matches = find_symbols(
        reader,
        args.term,
        label=args.label,
        external=args.external,
    )
    match matches:
        case MissingSymbolLookup():
            print("no nodes matched")
            return 1
        case AmbiguousSymbolLookup():
            print(f"{len(matches)} candidates:")
            for candidate in matches.candidates:
                identifier = candidate.location or candidate.display_name
                print(
                    f"  [{_primary_label(candidate)}] {identifier}  "
                    f"({candidate.display_name})"
                )
            print("narrow the term or add --label")
            return 1
        case UniqueSymbolLookup(candidate=selected):
            pass
        case _:
            assert_never(matches)
    selected_location = selected.location
    header = f"[{_primary_label(selected)}] {selected.display_name}"
    if selected_location and selected_location != selected.display_name:
        header = f"{header}  ({selected_location})"
    print(header)

    result = traverse(
        reader,
        selected.key,
        direction=args.direction,
        types=_parse_types(args.types),
        depth=args.depth,
    )
    for edge in result.edges:
        source = _describe_node(reader, edge.start)
        target = _describe_node(reader, edge.end)
        props = _format_props(edge.props)
        suffix = f"  ({props})" if props else ""
        print(f"    {source} -[{edge.type}]-> {target}{suffix}")

    if args.depth > 1:
        print(f"  -- nodes within {args.depth} hop(s), by label --")
        for label, count in sorted(
            result.label_summary.items(),
            key=_label_summary_order,
        ):
            print(f"    {label}: {count}")
    return 0


def _label_summary_order(entry: tuple[str, int]) -> tuple[int, str]:
    label, count = entry
    return (-count, label)


if __name__ == "__main__":
    raise SystemExit(main())
