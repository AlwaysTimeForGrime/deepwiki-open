# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "numpy>=2",
#   "pyarrow>=17",
# ]
# ///
"""Find the npm spam hubs that build.py leaves out of the exposure graph.

npm holds rings of packages published to farm token rewards: thousands of
throwaway packages, each declaring the same few "hub" packages as
dependencies so the hubs look widely used. Left in, the hubs rank among the
most depended-on packages in npm and the rings swamp the map.

The rings download their own hubs, but only a few thousand times a month
whatever the hub's size: teanager has 27,248 dependents and 5,046 downloads.
Real libraries are downloaded far more often than they are depended on (next
has 60,313 dependents in the graph and 390 million downloads). So a hub is an
npm package that fails a download test, in one of two ways:

- Template ring: at least MIN_DEPENDENTS direct dependents, at least
  TEMPLATE_SHARE of them template clones (packages whose description is
  shared, word for word, by at least TEMPLATE_COPIES packages), and fewer
  than DOWNLOAD_RATIO times its dependent count in downloads.
- Large and unused: at least LARGE_DEPENDENTS direct dependents and fewer
  downloads than dependents, whatever the dependents look like. This catches
  rings whose packages have random word names and their own descriptions.

Among the template candidates in the 2026-11-30 snapshot, every hub below
the line has at most 5,238 downloads, and the real libraries closest to it
sit near 15 times their dependents. A few small single-author monorepos,
whose sub-packages share one description, fall below the line too.
app_data.py keeps every hub and its dependents searchable, with the reason
they are not drawn. Download counts come from the public npm downloads API
for DOWNLOAD_WINDOW and are cached in <raw>/npm_downloads.json, so a rerun
reads the same numbers.

Writes <raw>/spam_hubs.json with each hub and the evidence for it.

Usage:

    uv run spam.py --raw ../data/raw
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

MIN_DEPENDENTS = 100
TEMPLATE_SHARE = 0.5
TEMPLATE_COPIES = 50
# Descriptions shorter than this ("test", "my app") are shared by honest
# packages too, so they never mark a clone.
TEMPLATE_MIN_CHARS = 12
DOWNLOAD_WINDOW = "2026-11-01:2026-11-30"
DOWNLOAD_RATIO = 6
LARGE_DEPENDENTS = 1000
HOLDING = "security holding package"
# The downloads API takes up to 128 unscoped names per request. Scoped names
# must be asked for one at a time, slowly enough to stay under its rate limit.
BULK = 128
SCOPED_PAUSE_SECONDS = 1.0
API = "https://api.npmjs.org/downloads/point"


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", file=sys.stderr, flush=True)


def not_a_package(names: pa.ChunkedArray, descriptions: pa.ChunkedArray) -> np.ndarray:
    """Rows that are not installable packages: bundled-dependency paths such
    as ``gateblu>5.5.1>fstream>inherits``, and npm's placeholders for removed
    malware."""
    bundled = pc.match_substring(names, ">").to_numpy(zero_copy_only=False)
    holding = pc.equal(pc.fill_null(descriptions, ""), HOLDING).to_numpy(zero_copy_only=False)
    return bundled | holding


def template_mask(systems: pa.ChunkedArray, descriptions: pa.ChunkedArray, real: np.ndarray) -> np.ndarray:
    """Packages whose description is shared by TEMPLATE_COPIES or more real
    packages of the same ecosystem."""
    text = pc.fill_null(descriptions, "")
    long_enough = pc.greater_equal(pc.utf8_length(pc.utf8_trim_whitespace(text)), TEMPLATE_MIN_CHARS)
    eligible = real & long_enough.to_numpy(zero_copy_only=False)
    key = pc.binary_join_element_wise(systems, text, "\x00")
    rows = np.flatnonzero(eligible)
    eligible_keys = key.take(pa.array(rows))
    counts = pa.table({"k": eligible_keys}).group_by("k").aggregate([("k", "count")])
    shared = counts.filter(pc.greater_equal(counts["k_count"], TEMPLATE_COPIES))["k"]
    hit = pc.is_in(eligible_keys, value_set=shared.combine_chunks()).to_numpy(zero_copy_only=False)
    mask = np.zeros(len(real), dtype=bool)
    mask[rows[hit]] = True
    return mask


def fetch(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "quantum-exposure-pipeline"})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return {}
            if error.code != 429 and error.code < 500:
                raise
            wait = 2 ** attempt * 5
            log(f"  {error.code} from the downloads API, retrying in {wait} s")
            time.sleep(wait)
    raise RuntimeError(f"the npm downloads API kept failing for {url}")


def downloads(names: list[str], cache_path: Path) -> dict[str, int]:
    """Downloads of each package in DOWNLOAD_WINDOW. A package the API does
    not know (unpublished since the snapshot) counts as zero."""
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    if cache.get("window") != DOWNLOAD_WINDOW:
        cache = {"window": DOWNLOAD_WINDOW, "downloads": {}}
    known: dict[str, int] = cache["downloads"]
    wanted = [name for name in names if name not in known]
    unscoped = [name for name in wanted if not name.startswith("@")]
    scoped = [name for name in wanted if name.startswith("@")]
    log(f"downloads: {len(names) - len(wanted):,} cached, {len(unscoped):,} unscoped and {len(scoped):,} scoped to fetch")
    for start in range(0, len(unscoped), BULK):
        batch = unscoped[start:start + BULK]
        quoted = ",".join(urllib.parse.quote(name, safe="") for name in batch)
        answer = fetch(f"{API}/{DOWNLOAD_WINDOW}/{quoted}")
        if len(batch) == 1:
            answer = {batch[0]: answer or None}
        for name in batch:
            entry = answer.get(name)
            known[name] = int(entry["downloads"]) if entry else 0
        cache_path.write_text(json.dumps(cache))
    for count, name in enumerate(scoped, 1):
        entry = fetch(f"{API}/{DOWNLOAD_WINDOW}/{urllib.parse.quote(name, safe='@')}")
        known[name] = int(entry["downloads"]) if entry else 0
        time.sleep(SCOPED_PAUSE_SECONDS)
        if count % 50 == 0:
            cache_path.write_text(json.dumps(cache))
            log(f"  {count:,} of {len(scoped):,} scoped")
    cache_path.write_text(json.dumps(cache))
    return {name: known[name] for name in names}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--raw", type=Path, required=True)
    args = parser.parse_args()

    log("loading")
    nodes = pq.read_table(args.raw / "nodes.parquet", columns=["id", "system", "name", "description"])
    nodes = nodes.take(pc.sort_indices(nodes["id"]))
    n = nodes.num_rows
    if not np.array_equal(nodes["id"].to_numpy(), np.arange(n)):
        raise ValueError("node ids are not dense 0..n-1")
    edges = pq.read_table(args.raw / "edges.parquet")
    src = edges["src"].to_numpy().astype(np.int64)
    dst = edges["dst"].to_numpy().astype(np.int64)

    real = ~not_a_package(nodes["name"], nodes["description"])
    log(f"{n - int(real.sum()):,} rows are not packages")
    template = template_mask(nodes["system"], nodes["description"], real)
    log(f"{int(template.sum()):,} template clones")

    inside = real[src] & real[dst]
    dependents = np.bincount(dst[inside], minlength=n)
    from_clones = np.bincount(dst[inside], weights=template[src[inside]], minlength=n)
    npm = pc.equal(nodes["system"], "NPM").to_numpy(zero_copy_only=False)
    share = np.divide(from_clones, dependents, out=np.zeros(n), where=dependents > 0)
    template_ring = npm & (dependents >= MIN_DEPENDENTS) & (share >= TEMPLATE_SHARE)
    large = npm & (dependents >= LARGE_DEPENDENTS)
    candidates = np.flatnonzero(template_ring | large)
    names = nodes["name"].to_numpy(zero_copy_only=False)
    log(
        f"{int(template_ring.sum()):,} npm packages with {MIN_DEPENDENTS}+ dependents, mostly template clones, "
        f"and {int(large.sum()):,} with {LARGE_DEPENDENTS:,}+ dependents"
    )

    counts = downloads([str(names[i]) for i in candidates], args.raw / "npm_downloads.json")
    hubs = []
    for i in candidates:
        got = counts[str(names[i])]
        if template_ring[i] and got < DOWNLOAD_RATIO * dependents[i]:
            test = "template ring"
        elif large[i] and got < dependents[i]:
            test = "large and unused"
        else:
            continue
        hubs.append({
            "id": int(i),
            "name": str(names[i]),
            "test": test,
            "dependents": int(dependents[i]),
            "template_share": round(float(share[i]), 4),
            "downloads": got,
        })
    hubs.sort(key=lambda hub: -hub["dependents"])
    document = {
        "rule": {
            "min_dependents": MIN_DEPENDENTS,
            "template_share": TEMPLATE_SHARE,
            "template_copies": TEMPLATE_COPIES,
            "template_min_chars": TEMPLATE_MIN_CHARS,
            "download_window": DOWNLOAD_WINDOW,
            "downloads_below_dependents_times": DOWNLOAD_RATIO,
            "large_dependents": LARGE_DEPENDENTS,
        },
        "candidates": int(candidates.size),
        "hubs": hubs,
    }
    (args.raw / "spam_hubs.json").write_text(json.dumps(document, indent=1) + "\n")
    log(f"{len(hubs):,} spam hubs of {candidates.size:,} candidates -> {args.raw / 'spam_hubs.json'}")
    for hub in hubs[:15]:
        log(f"  {hub['name']}: {hub['dependents']:,} dependents, {hub['template_share']:.0%} clones, {hub['downloads']:,} downloads")


if __name__ == "__main__":
    main()
