# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "numpy>=2",
#   "pyarrow>=17",
# ]
# ///
"""Write the viewer's lookup files: a search index and per-package details.

    uv run app_data.py --raw ../data/raw --build ../data/build --out ../data/site

Reads extract.py's nodes, build.py's whole-graph columns and layout.ts's
positions, and writes, under --out/data:

  search/index.json        the first lowercased name of each shard, and
                           which suggestion files exist
  search/s/<i>.txt         shard i: names from starts[i] up to starts[i + 1],
                           in lowercase order, about 128 KB each. They
                           are tab-separated, named .txt so CDNs compress
                           them as text/plain
  search/top/<hex>.json    for prefixes whose names run across more than
                           one shard, their most depended-on names, grouped
                           by the prefix's first two characters (hex)
  details/<k>.json         drawn packages k*1024 .. k*1024+1023: version,
                           description and the exposure path with positions
  meta.json                counts and the snapshot date

Search covers all packages in the snapshot, not only the drawn ones, so any
npm or PyPI name gets an answer. A shard line is

  name  ecosystem(n|p)  distance(or empty)  drawn  target  dependents  spam(s|empty)

where ``target`` is the drawn node to show: the package itself when drawn,
otherwise the dependency its exposure path runs through, which is always
drawn because it has a dependent. ``spam`` is s for a package build.py left
out as an npm spam hub or a dependent of one. Rows that are not packages
(bundled-dependency paths, malware placeholders) are not searchable.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from build import DEPENDS_ON_SPAM, NOT_A_PACKAGE, SPAM_HUB, UNREACHED, log

SPAM = (SPAM_HUB, DEPENDS_ON_SPAM)
SHARD_TARGET_BYTES = 128 * 1024
DETAIL_BLOCK = 1024
TOP_SUGGESTIONS = 8
# Suggestion lists only for prefixes this short. A longer prefix that runs
# across shards is read from its first few shards instead.
MAX_TOP_PREFIX = 3
DESCRIPTION_CHARS = 140




def common_prefix(a: str, b: str) -> str:
    limit = min(len(a), len(b))
    index = 0
    while index < limit and a[index] == b[index]:
        index += 1
    return a[:index]


def top_file_key(prefix: str) -> str:
    return prefix[:2]


def write_search(data: Path, keys_sorted: np.ndarray, lines_sorted: np.ndarray, deps_sorted: np.ndarray) -> None:
    """Range shards over the sorted lowercase names, plus suggestion lists
    for the prefixes whose names run across more than one shard."""
    n = keys_sorted.size
    sizes = np.fromiter((len(line.encode("utf-8")) for line in lines_sorted), dtype=np.int64, count=n)
    ends = np.cumsum(sizes)
    starts: list[int] = [0]
    while True:
        boundary = int(np.searchsorted(ends, ends[starts[-1]] - sizes[starts[-1]] + SHARD_TARGET_BYTES, side="right"))
        boundary = max(boundary, starts[-1] + 1)
        # Never split one name across shards, so an exact lookup reads one.
        while boundary < n and keys_sorted[boundary] == keys_sorted[boundary - 1]:
            boundary += 1
        if boundary >= n:
            break
        starts.append(boundary)
    bounds = starts + [n]
    for shard, (lo, hi) in enumerate(zip(bounds[:-1], bounds[1:])):
        with open(data / "search" / "s" / f"{shard}.txt", "w", encoding="utf-8") as handle:
            handle.writelines(lines_sorted[lo:hi])

    spanning: set[str] = set()
    for boundary in starts[1:]:
        shared = common_prefix(keys_sorted[boundary - 1], keys_sorted[boundary])
        for length in range(1, min(len(shared), MAX_TOP_PREFIX) + 1):
            spanning.add(shared[:length])
    tops: dict[str, dict[str, list[str]]] = {}
    for prefix in sorted(spanning):
        lo = int(np.searchsorted(keys_sorted, prefix, side="left"))
        hi = int(np.searchsorted(keys_sorted, prefix + "\U0010ffff", side="left"))
        segment = deps_sorted[lo:hi]
        take = min(TOP_SUGGESTIONS, segment.size)
        best = np.argpartition(-segment, take - 1)[:take] if segment.size > take else np.arange(segment.size)
        best = best[np.argsort(-segment[best], kind="stable")]
        tops.setdefault(top_file_key(prefix), {})[prefix] = [lines_sorted[lo + i].rstrip("\n") for i in best]
    for key, entries in tops.items():
        name = key.encode("utf-8").hex()
        (data / "search" / "top" / f"{name}.json").write_text(json.dumps(entries, separators=(",", ":"), ensure_ascii=False))
    index = {
        "version": 2,
        "starts": [keys_sorted[i] for i in starts],
        "topFiles": sorted(tops),
    }
    (data / "search" / "index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    log(f"{len(starts):,} search shards, {len(spanning):,} spanning prefixes in {len(tops):,} files")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = args.out / "data"
    for sub in ("search", "details"):
        shutil.rmtree(data / sub, ignore_errors=True)
    (data / "search" / "s").mkdir(parents=True)
    (data / "search" / "top").mkdir(parents=True)
    (data / "details").mkdir(parents=True)

    log("loading")
    nodes = pq.read_table(args.raw / "nodes.parquet", columns=["id", "system", "name", "version", "deprecated", "description"])
    order_by_id = np.argsort(nodes["id"].to_numpy())
    names = nodes["name"].to_numpy(zero_copy_only=False)[order_by_id]
    systems = nodes["system"].to_numpy(zero_copy_only=False)[order_by_id]
    n = len(names)
    full = args.build / "full"
    distance = np.fromfile(full / "distance.u8", dtype=np.uint8)
    via = np.fromfile(full / "via.i64", dtype=np.int64)
    dependents = np.fromfile(full / "dependents.i64", dtype=np.int64)
    drawn_index = np.fromfile(full / "drawn_index.i64", dtype=np.int64)
    excluded = np.fromfile(full / "excluded.u8", dtype=np.uint8)
    for name, column in (("distance", distance), ("via", via), ("dependents", dependents), ("drawn_index", drawn_index), ("excluded", excluded)):
        if column.size != n:
            raise ValueError(f"{name} has {column.size} values for {n} packages; rerun build.py")
    package_ids = np.fromfile(args.build / "layout-input" / "package_ids.u32", dtype=np.uint32).astype(np.int64)
    positions = np.fromfile(args.build / "layout" / "positions.f32", dtype=np.float32).reshape(-1, 2)
    if positions.shape[0] != package_ids.size:
        raise ValueError("positions and package_ids disagree; rerun layout.ts")
    if not np.array_equal(drawn_index[package_ids], np.arange(package_ids.size)):
        raise ValueError("drawn_index does not match package_ids; rerun build.py and layout.ts")
    # Only drawn packages have details, so convert only their text columns,
    # indexed by drawn index.
    drawn_rows = pa.array(order_by_id[package_ids])
    versions = nodes["version"].take(drawn_rows).to_numpy(zero_copy_only=False)
    deprecated = nodes["deprecated"].take(drawn_rows).to_numpy(zero_copy_only=False)
    descriptions = nodes["description"].take(drawn_rows).to_numpy(zero_copy_only=False)

    # --- search
    log("search lines")
    eco = np.where(systems == "NPM", "n", "p")
    exposed = distance != UNREACHED
    target = np.where(drawn_index >= 0, drawn_index, np.where(via >= 0, drawn_index[np.maximum(via, 0)], -1))
    if np.any(exposed & (target < 0)):
        raise ValueError("an exposed package has no drawn node to show")
    spam = np.isin(excluded, SPAM)
    searchable = np.flatnonzero(excluded != NOT_A_PACKAGE)
    lines = np.empty(searchable.size, dtype=object)
    for row, i in enumerate(searchable):
        name = names[i]
        if "\t" in name or "\n" in name:
            raise ValueError(f"package name with a tab or newline: {name!r}")
        lines[row] = (
            f"{name}\t{eco[i]}\t{int(distance[i]) if exposed[i] else ''}\t"
            f"{1 if drawn_index[i] >= 0 else 0}\t{target[i] if target[i] >= 0 else ''}\t{dependents[i]}\t"
            f"{'s' if spam[i] else ''}\n"
        )
    keys = np.array([names[i].lower() for i in searchable], dtype=object)
    order = np.argsort(keys, kind="stable")
    log(f"sharding {searchable.size:,} searchable packages")
    write_search(data, keys[order], lines[order], dependents[searchable][order])

    # --- details of drawn packages
    log("details")
    drawn_count = package_ids.size
    for block_start in range(0, drawn_count, DETAIL_BLOCK):
        block = []
        for drawn in range(block_start, min(drawn_count, block_start + DETAIL_BLOCK)):
            i = int(package_ids[drawn])
            path = []
            hop = i
            while hop >= 0:
                d = int(drawn_index[hop])
                x, y = positions[d]
                path.append([d, names[hop], round(float(x), 2), round(float(y), 2)])
                hop = int(via[hop])
            if not exposed[i]:
                path = path[:1]
            description = " ".join((descriptions[drawn] or "").split())
            if len(description) > DESCRIPTION_CHARS:
                description = description[: DESCRIPTION_CHARS - 3].rstrip() + "..."
            block.append([
                names[i],
                eco[i],
                versions[drawn],
                int(distance[i]) if exposed[i] else None,
                int(dependents[i]),
                bool(deprecated[drawn]),
                description,
                path,
            ])
        with open(data / "details" / f"{block_start // DETAIL_BLOCK}.json", "w", encoding="utf-8") as handle:
            json.dump(block, handle, separators=(",", ":"), ensure_ascii=False)
    log(f"{(drawn_count + DETAIL_BLOCK - 1) // DETAIL_BLOCK:,} detail files")

    stats = json.loads((args.build / "stats.json").read_text())
    shutil.copyfile(Path(__file__).parent / "seeds.json", data / "seeds.json")
    meta = {
        "snapshot": stats["snapshot"],
        "packages": stats["packages"],
        "dependencyEdges": stats["dependency_edges"],
        "drawnNodes": stats["drawn_nodes"],
        "drawnEdges": stats["drawn_edges"],
        "byEcosystem": {eco: {k: v[k] for k in ("packages", "exposed", "drawn")} for eco, v in stats["by_ecosystem"].items()},
        "leftOutAsSpam": stats["left_out"]["spam_hubs"] + stats["left_out"]["depends_on_spam_hub"],
        "detailBlock": DETAIL_BLOCK,
    }
    (data / "meta.json").write_text(json.dumps(meta, indent=1))
    log("done")


if __name__ == "__main__":
    main()
