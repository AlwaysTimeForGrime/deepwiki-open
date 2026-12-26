"""Export the reflex-self CALLS graph to a self-contained interactive HTML
viewer (vis-network via CDN). Node color = package area, size = pagerank,
tooltip carries the stamped analytics props."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

SNAP = "data/relate/reflex-self.rl"
OUT = "data/relate/reflex-self-graph.html"


def pkg_area(path: str | None) -> str:
    if not path:
        return "external"
    p = path.replace("\\", "/")
    if "/cerberus_bench/reflex/app/" in p:
        return "reflex/app"
    if "/cerberus_bench/reflex/adapters/" in p:
        return "reflex/adapters"
    if "/cerberus_bench/reflex/model/" in p:
        return "reflex/model"
    if "/cerberus_bench/reflex/ports/" in p:
        return "reflex/ports"
    if "/cerberus_bench/reflex/cli/" in p:
        return "reflex/cli"
    if "/cerberus_bench/reflex/cypher/" in p:
        return "reflex/cypher"
    if "/cerberus_bench/reflex/helpers/" in p:
        return "reflex/helpers"
    if "/cerberus_bench/reflex/" in p:
        return "reflex/legacy"
    if "/cerberus_bench/" in p:
        rest = p.split("/cerberus_bench/")[1]
        parts = rest.split("/")
        return "bench/" + parts[0] if len(parts) > 1 else "bench core"
    if "/cerberus_bench_cli/" in p:
        return "bench_cli"
    if "/tests/" in p:
        return "tests"
    return "other"


def main() -> None:
    import relate

    db = relate.connect(SNAP)
    nodes = {}
    for row in db.execute(
        """
        MATCH (n) WHERE n.pagerank IS NOT NULL
        RETURN id(n) AS nid, n.name AS name, n.path AS path,
               labels(n) AS labels, n.pagerank AS pr, n.dagLevel AS lvl,
               n.inCycle AS cyc, n.louvain AS lv, n.core AS core,
               n.betweenness AS bw, n.callSites AS cs
        """
    ):
        r = dict(row)
        area = pkg_area(r["path"])
        nodes[r["nid"]] = {
            "id": r["nid"],
            "label": r["name"] or "?",
            "title": (
                f"{r['name']}\\n{r['path']}\\n"
                f"pagerank={r['pr']:.5f} dagLevel={r['lvl']} "
                f"core={r['core']} louvain={r['lv']} "
                f"inCycle={r['cyc']} callSites={r['cs']}"
            ),
            "group": area,
            "value": max(4.0, 4.0 + 60.0 * (r["pr"] or 0) * 200),
        }
    edges = []
    for row in db.execute(
        "MATCH (a)-[r:CALLS]->(b) WHERE a.pagerank IS NOT NULL "
        "AND b.pagerank IS NOT NULL RETURN id(a) AS s, id(b) AS e"
    ):
        edges.append({"from": row["s"], "to": row["e"]})
    db.close()

    areas = sorted({nd["group"] for nd in nodes.values()})
    palette = [
        "#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f",
        "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#bab0ac",
        "#86bcb6", "#d37295", "#8cd17d", "#b6992d", "#499894",
        "#e15759", "#79706e", "#d4a6c8", "#ffbe7d",
    ]
    color_map = {a: palette[i % len(palette)] for i, a in enumerate(areas)}
    for nd in nodes.values():
        nd["color"] = {"background": color_map[nd["group"]], "border": "#333", "highlight": {"background": "#fff", "border": "#000"}}

    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>reflex-self CALLS graph</title>
<script src="https://unpkg.com/vis-network/standalone/umd/vis-network.min.js"></script>
<style>body{{margin:0;font-family:sans-serif}} #info{{position:fixed;top:8px;left:8px;background:#fffdd0;padding:6px 10px;font-size:12px;z-index:9}}</style>
</head><body>
<div id="info">reflex-self CALLS graph — {len(nodes)} nodes / {len(edges)} edges — color=package area, size=pagerank — drag to rearrange, scroll to zoom</div>
<div id="graph" style="width:100vw;height:100vh"></div>
<script>
const nodes = new vis.DataSet({json.dumps(list(nodes.values()), separators=(',', ':'))});
const edges = new vis.DataSet({json.dumps(edges, separators=(',', ':'))});
const container = document.getElementById('graph');
const data = {{nodes, edges}};
const options = {{
  physics: {{solver: 'forceAtlas2Based', forceAtlas2Based: {{gravity: -60, centralGravity: 0.005, springLength: 60, springConstant: 0.08}}, stabilization: {{iterations: 300}}}},
  nodes: {{shape: 'dot', font: {{size: 10, face: 'monospace'}}, borderWidth: 1}},
  edges: {{color: {{color: '#bbb', highlight: '#f00'}}, width: 0.5, smooth: {{type: 'continuous', roundness: 0.2}}}},
  interaction: {{hover: true, tooltipDelay: 100, navigationButtons: true}}
}};
new vis.Network(container, data, options);
</script></body></html>"""

    Path(OUT).write_text(html, encoding="utf-8")
    print(f"wrote {OUT} ({len(nodes)} nodes, {len(edges)} edges)")
    print("areas:", {a: color_map[a] for a in areas})


if __name__ == "__main__":
    main()
