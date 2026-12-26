# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "numpy>=2",
#   "pyarrow>=17",
# ]
# ///
"""Turn the deps.dev package graph into an exposure graph.

Reads nodes.parquet and edges.parquet from extract.py and spam_hubs.json from
spam.py, then:

0. Leaves out rows that are not packages people install: npm bundled-
   dependency paths (``gateblu>5.5.1>fstream>inherits``), npm's placeholders
   for removed malware, the npm spam hubs spam.py found and every package
   that depends on one. Their edges go too, so they neither count as
   dependents nor carry exposure. Spam stays listed in excluded.csv.gz.
1. Marks the seed packages in seeds.json (distance 0).
2. Walks from the seeds to their dependents, breadth first, so every package
   gets the fewest dependency hops between it and a seed, the dependency it
   inherits that from ("via") and the seed at the end of the chain. Among
   equally short chains it follows the most depended-on package, so the path a
   reader sees runs through names they know.
3. Picks the packages to draw: every package with at least one dependent
   inside the npm/PyPI graph, plus every package on an exposure path of one of
   those. Packages nothing depends on and that reach no seed are leaves of the
   ecosystem and stay in the downloadable dataset only.
4. Writes the drawn graph as flat binary columns for layout.ts, and the full
   dataset as CSV for anyone to download.

Usage:

    uv run build.py --raw ../data/raw --out ../data/build
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from spam import not_a_package

UNREACHED = 255
SEEDS_PATH = Path(__file__).parent / "seeds.json"
SYSTEM_LABEL = {"NPM": "npm", "PYPI": "PyPI"}

# Why a row is left out, in full/excluded.u8. app_data.py reads the codes.
KEPT, NOT_A_PACKAGE, SPAM_HUB, DEPENDS_ON_SPAM = 0, 1, 2, 3
EXCLUDED_REASON = {SPAM_HUB: "spam hub", DEPENDS_ON_SPAM: "depends on a spam hub"}


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", file=sys.stderr, flush=True)


def load(raw: Path):
    nodes = pq.read_table(raw / "nodes.parquet")
    order = np.argsort(nodes["id"].to_numpy())
    ids = nodes["id"].to_numpy()[order]
    if not np.array_equal(ids, np.arange(len(ids))):
        raise ValueError("node ids are not dense 0..n-1")
    columns = {
        name: nodes[name].to_numpy(zero_copy_only=False)[order]
        for name in ("system", "name", "version", "deprecated", "description")
    }
    edges = pq.read_table(raw / "edges.parquet")
    # int64 once: every index computation below runs in int64.
    src = edges["src"].to_numpy().astype(np.int64)
    dst = edges["dst"].to_numpy().astype(np.int64)
    return columns, src, dst


def exclusions(columns, src, dst, hubs_doc):
    """Reason code per row, and for each row that depends on a spam hub,
    the most depended-on hub it names (else -1)."""
    n = len(columns["name"])
    reason = np.zeros(n, dtype=np.uint8)
    reason[not_a_package(pa.chunked_array([columns["name"]]), pa.chunked_array([columns["description"]]))] = NOT_A_PACKAGE
    hub_ids = np.asarray([hub["id"] for hub in hubs_doc["hubs"]], dtype=np.int64)
    for hub in hubs_doc["hubs"]:
        if columns["name"][hub["id"]] != hub["name"] or columns["system"][hub["id"]] != "NPM":
            raise ValueError(f"spam_hubs.json does not match nodes.parquet at id {hub['id']}; rerun spam.py")
    reason[hub_ids] = SPAM_HUB
    hub = np.zeros(n, dtype=bool)
    hub[hub_ids] = True
    hub_dependents = np.bincount(dst[hub[dst]], minlength=n)
    onto_hub = hub[dst] & (reason[src] == KEPT)
    by_size = np.lexsort((-hub_dependents[dst[onto_hub]], src[onto_hub]))
    dependents_of_hub, first = np.unique(src[onto_hub][by_size], return_index=True)
    spam_hub = np.full(n, -1, dtype=np.int64)
    spam_hub[dependents_of_hub] = dst[onto_hub][by_size][first]
    reason[dependents_of_hub] = DEPENDS_ON_SPAM
    return reason, spam_hub


def csr(keys: np.ndarray, values: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(keys, kind="stable")
    counts = np.bincount(keys, minlength=n)
    offsets = np.zeros(n + 1, dtype=np.int64)
    np.cumsum(counts, out=offsets[1:])
    return offsets, values[order]


def neighbours(offsets: np.ndarray, targets: np.ndarray, frontier: np.ndarray):
    """All (from, to) pairs leaving the frontier, vectorized."""
    starts = offsets[frontier]
    counts = offsets[frontier + 1] - starts
    total = int(counts.sum())
    if total == 0:
        empty = np.empty(0, dtype=np.int64)
        return empty, empty
    origin = np.repeat(frontier, counts)
    base = np.repeat(starts - np.cumsum(counts) + counts, counts)
    positions = base + np.arange(total)
    return origin, targets[positions].astype(np.int64)


def exposure_bfs(n, src, dst, seeds, dependents):
    """Fewest hops from each package down its dependencies to a seed."""
    # Exposure flows from a dependency to its dependents: dst -> src.
    offsets, targets = csr(dst, src, n)
    distance = np.full(n, UNREACHED, dtype=np.uint8)
    via = np.full(n, -1, dtype=np.int64)
    seed_of = np.full(n, -1, dtype=np.int64)
    distance[seeds] = 0
    seed_of[seeds] = seeds
    frontier = np.asarray(seeds, dtype=np.int64)
    level = 0
    while frontier.size:
        level += 1
        if level >= UNREACHED:
            raise RuntimeError("exposure chain longer than 254 hops")
        origin, reached = neighbours(offsets, targets, frontier)
        fresh = distance[reached] == UNREACHED
        origin, reached = origin[fresh], reached[fresh]
        # Prefer the most depended-on parent for each newly reached package.
        order = np.lexsort((-dependents[origin], reached))
        origin, reached = origin[order], reached[order]
        reached, first = np.unique(reached, return_index=True)
        origin = origin[first]
        distance[reached] = level
        via[reached] = origin
        seed_of[reached] = seed_of[origin]
        if level <= 12 or reached.size == 0:
            log(f"  distance {level}: {reached.size:,} packages")
        frontier = reached
    return distance, via, seed_of


def resolve_seeds(columns, seeds_doc):
    seed_names = pa.array(sorted({seed["name"] for seed in seeds_doc["seeds"]}))
    named = np.flatnonzero(pc.is_in(pa.array(columns["name"], pa.string()), value_set=seed_names).to_numpy(zero_copy_only=False))
    index = {(columns["system"][i], columns["name"][i]): int(i) for i in named}
    found, missing = [], []
    for seed in seeds_doc["seeds"]:
        key = (seed["system"], seed["name"])
        if key in index:
            found.append(index[key])
        else:
            missing.append(f"{seed['system']}:{seed['name']}")
    return np.asarray(found, dtype=np.int64), missing


def select(distance, via, dependents):
    """Packages that are depended on, plus the exposure chains of those."""
    keep = dependents > 0
    keep |= distance == 0
    # Close over exposure chains so every drawn package can show its path.
    frontier = np.flatnonzero(keep & (via >= 0))
    while frontier.size:
        parents = via[frontier]
        parents = parents[~keep[parents]]
        parents = np.unique(parents)
        keep[parents] = True
        frontier = parents[via[parents] >= 0]
    return keep


def write_csv_gz(path: Path, table: pa.Table) -> None:
    with pa.CompressedOutputStream(str(path), "gzip") as stream:
        pacsv.write_csv(table, stream)
    log(f"wrote {path}")


def labels(columns, rows: np.ndarray) -> np.ndarray:
    """``npm:name`` or ``PyPI:name`` for each row index."""
    return np.array([f"{SYSTEM_LABEL[columns['system'][i]]}:{columns['name'][i]}" for i in rows], dtype=object)


def exposure_paths(distance, via, label_of) -> dict[int, str]:
    """``package > dependency > ... > seed`` for every exposed row, built in
    distance order so each path extends its dependency's path once."""
    exposed = np.flatnonzero(distance != UNREACHED)
    paths: dict[int, str] = {}
    for i in exposed[np.argsort(distance[exposed], kind="stable")]:
        parent = int(via[i])
        paths[int(i)] = label_of[int(i)] if parent < 0 else f"{label_of[int(i)]} > {paths[parent]}"
    return paths


def write_dataset(out: Path, columns, distance, via, seed_of, dependents, drawn, reason):
    rows = np.flatnonzero(reason == KEPT)
    exposed = distance[rows] != UNREACHED
    # Labels are needed only for rows on some exposure path.
    on_path = np.flatnonzero(distance != UNREACHED)
    label_of = dict(zip(on_path.tolist(), labels(columns, on_path)))
    paths = exposure_paths(distance, via, label_of)

    def label_column(target: np.ndarray) -> pa.Array:
        return pa.array([label_of[int(t)] if t >= 0 else None for t in target], pa.string())

    table = pa.table({
        "id": rows,
        "ecosystem": pa.array([SYSTEM_LABEL[s] for s in columns["system"][rows]], pa.string()),
        "name": pa.array(columns["name"][rows], pa.string()),
        "version": pa.array(columns["version"][rows], pa.string()),
        "deprecated": columns["deprecated"][rows].astype(bool).astype(np.uint8),
        "exposure_distance": pa.array(distance[rows], mask=~exposed),
        "exposed_via": label_column(via[rows]),
        "nearest_crypto_seed": label_column(seed_of[rows]),
        "path_to_seed": pa.array([paths.get(int(i)) for i in rows], pa.string()),
        "direct_dependents": dependents[rows],
        "drawn": drawn[rows].astype(np.uint8),
        "description": pa.array(columns["description"][rows], pa.string()),
    })
    write_csv_gz(out / "packages.csv.gz", table)


def write_excluded(out: Path, columns, reason, spam_hub):
    rows = np.flatnonzero((reason == SPAM_HUB) | (reason == DEPENDS_ON_SPAM))
    hubs = spam_hub[rows]
    table = pa.table({
        "id": rows,
        "ecosystem": pa.array([SYSTEM_LABEL[s] for s in columns["system"][rows]], pa.string()),
        "name": pa.array(columns["name"][rows], pa.string()),
        "reason": pa.array([EXCLUDED_REASON[int(r)] for r in reason[rows]], pa.string()),
        "spam_hub": pa.array([columns["name"][h] if h >= 0 else None for h in hubs], pa.string()),
    })
    write_csv_gz(out / "excluded.csv.gz", table)


def write_edges(out: Path, src, dst):
    write_csv_gz(out / "dependencies.csv.gz", pa.table({"package_id": src, "depends_on_id": dst}))


def write_layout_inputs(out: Path, columns, src, dst, distance, via, seed_of, dependents, keep):
    """Flat little-endian columns for layout.ts, indexed by drawn-node index."""
    drawn = np.flatnonzero(keep)
    remap = np.full(keep.size, -1, dtype=np.int64)
    remap[drawn] = np.arange(drawn.size)
    edge_keep = keep[src] & keep[dst]
    edges = np.stack([remap[src[edge_keep]], remap[dst[edge_keep]]], axis=1).astype(np.uint32)
    layout = out / "layout-input"
    layout.mkdir(parents=True, exist_ok=True)
    edges.tofile(layout / "edges.u32")
    drawn.astype(np.uint32).tofile(layout / "package_ids.u32")
    distance[drawn].tofile(layout / "distance.u8")
    np.where(via[drawn] >= 0, remap[np.maximum(via[drawn], 0)], -1).astype(np.int32).tofile(layout / "via.i32")
    np.where(seed_of[drawn] >= 0, remap[np.maximum(seed_of[drawn], 0)], -1).astype(np.int32).tofile(layout / "seed.i32")
    dependents[drawn].astype(np.uint32).tofile(layout / "dependents.u32")
    np.asarray([0 if s == "NPM" else 1 for s in columns["system"][drawn]], dtype=np.uint8).tofile(layout / "ecosystem.u8")
    with open(layout / "names.txt", "w") as handle:
        for i in drawn:
            name = columns["name"][i]
            if "\n" in name:
                raise ValueError(f"package name with a newline: {name!r}")
            handle.write(name + "\n")
    with open(layout / "versions.txt", "w") as handle:
        for i in drawn:
            handle.write(columns["version"][i].replace("\n", " ") + "\n")
    with open(layout / "descriptions.txt", "w") as handle:
        for i in drawn:
            handle.write(" ".join(columns["description"][i].split()) + "\n")
    log(f"layout input: {drawn.size:,} nodes, {edges.shape[0]:,} edges -> {layout}")
    return drawn.size, int(edges.shape[0])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    log("loading")
    columns, src, dst = load(args.raw)
    n = len(columns["name"])
    snapshot = (args.raw / "SNAPSHOT").read_text().strip()
    log(f"{n:,} rows, {src.size:,} dependency edges, snapshot {snapshot}")

    hubs_doc = json.loads((args.raw / "spam_hubs.json").read_text())
    reason, spam_hub = exclusions(columns, src, dst, hubs_doc)
    kept = reason == KEPT
    edge_kept = kept[src] & kept[dst]
    excluded_counts = {
        "not_packages": int((reason == NOT_A_PACKAGE).sum()),
        "spam_hubs": int((reason == SPAM_HUB).sum()),
        "depends_on_spam_hub": int((reason == DEPENDS_ON_SPAM).sum()),
        "dependency_edges": int((~edge_kept).sum()),
    }
    src, dst = src[edge_kept], dst[edge_kept]
    log(f"left out: {json.dumps(excluded_counts)}")
    log(f"{int(kept.sum()):,} packages, {src.size:,} dependency edges")
    dependents = np.bincount(dst, minlength=n).astype(np.int64)

    seeds_doc = json.loads(SEEDS_PATH.read_text())
    seeds, missing = resolve_seeds(columns, seeds_doc)
    if missing:
        log(f"seeds not in the snapshot: {', '.join(missing)}")
    log(f"{seeds.size} seeds")
    if not kept[seeds].all():
        raise ValueError(f"a seed is left out as spam or not a package: {[columns['name'][i] for i in seeds[~kept[seeds]]]}")

    distance, via, seed_of = exposure_bfs(n, src, dst, seeds, dependents)
    keep = select(distance, via, dependents)
    drawn_nodes, drawn_edges = write_layout_inputs(
        args.out, columns, src, dst, distance, via, seed_of, dependents, keep,
    )

    # Whole-graph columns, for app_data.py's search index.
    full = args.out / "full"
    full.mkdir(parents=True, exist_ok=True)
    distance.tofile(full / "distance.u8")
    via.tofile(full / "via.i64")
    dependents.tofile(full / "dependents.i64")
    np.where(keep, np.cumsum(keep) - 1, -1).astype(np.int64).tofile(full / "drawn_index.i64")
    reason.tofile(full / "excluded.u8")

    dataset = args.out / "dataset"
    dataset.mkdir(parents=True, exist_ok=True)
    write_dataset(dataset, columns, distance, via, seed_of, dependents, keep, reason)
    write_excluded(dataset, columns, reason, spam_hub)
    write_edges(dataset, src, dst)

    systems = columns["system"]
    stats = {"snapshot": snapshot, "packages": int(kept.sum()), "dependency_edges": int(src.size),
             "drawn_nodes": drawn_nodes, "drawn_edges": drawn_edges, "left_out": excluded_counts,
             "spam_rule": hubs_doc["rule"],
             "seeds_found": int(seeds.size), "seeds_missing": missing, "by_ecosystem": {}}
    for system in ("NPM", "PYPI"):
        mask = (systems == system) & kept
        exposed = mask & (distance != UNREACHED)
        stats["by_ecosystem"][SYSTEM_LABEL[system]] = {
            "packages": int(mask.sum()),
            "exposed": int(exposed.sum()),
            "drawn": int((mask & keep).sum()),
            "drawn_exposed": int((exposed & keep).sum()),
            "by_distance": {
                str(d): int((mask & (distance == d)).sum())
                for d in range(int(distance[exposed].max()) + 1 if exposed.any() else 0)
            },
        }
    (args.out / "stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    log(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
