"""Export the ENTIRE reflex-self snapshot to a sigma.js (WebGL) viewer.
Layout precomputed with igraph FR — sigma renders positions, no JS physics."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

SNAP = "data/relate/reflex-self.rl"
OUT = "data/relate/reflex-self-sigma.html"

LABEL_COLORS = {
    "Function": "#4e79a7", "Class": "#f28e2b", "Variable": "#e15759",
    "Module": "#76b7b2", "File": "#59a14f", "Chunk": "#edc948",
    "ExternalFunction": "#b07aa1", "ExternalClass": "#ff9da7",
    "Repository": "#8cd17d", "ReflexRevision": "#bab0ac",
}
EDGE_COLORS = {
    "CALLS": "#4e79a7", "CALLS_EXTERNAL": "#b07aa1", "CONTAINS": "#bbbbbb",
    "CHUNK_OF": "#e8c84a", "REFERENCES": "#59a14f",
    "REFERENCES_EXTERNAL": "#86bcb6", "IMPORTS": "#f28e2b",
    "INSTANTIATES": "#e15759", "DECLARES": "#9c755f",
    "DECORATED_BY": "#d37295", "RAISES": "#499894",
    "INHERITS": "#8cd17d", "OVERRIDES": "#bab0ac", "EVAL_TYPE": "#ffbe7d",
}


def main() -> None:
    import igraph as ig
    import relate

    db = relate.connect(SNAP)
    raw_nodes = []
    for row in db.execute(
        "MATCH (n) RETURN id(n) AS nid, labels(n) AS labels, properties(n) AS props"
    ):
        raw_nodes.append(dict(row))
    raw_edges = [dict(r) for r in db.execute(
        "MATCH (a)-[r]->(b) RETURN id(a) AS s, id(b) AS e, type(r) AS t"
    )]
    db.close()

    ids = [r["nid"] for r in raw_nodes]
    idx = {v: i for i, v in enumerate(ids)}
    g = ig.Graph(
        n=len(ids),
        edges=[(idx[r["s"]], idx[r["e"]]) for r in raw_edges],
        directed=False,
    )
    lay = g.layout_fruchterman_reingold(niter=300)
    coords = lay.coords
    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]

    nodes = []
    for i, r in enumerate(raw_nodes):
        props = r["props"] or {}
        labels = r["labels"] or ["?"]
        primary = labels[0]
        name = (props.get("name") or props.get("qualified_name")
                or props.get("path") or str(r["nid"]))
        path = props.get("path") or ""
        line = props.get("line_number")
        loc = f"{path}:{line}" if path and line is not None else path
        pr = props.get("pagerank")
        tooltip = f"{primary} {name}\\n{loc}"
        if pr is not None:
            tooltip += (f"\\npagerank={pr:.5f} dagLevel={props.get('dagLevel')} "
                        f"core={props.get('core')} inCycle={props.get('inCycle')}")
        nodes.append({
            "key": str(r["nid"]),
            "x": float(xs[i]), "y": float(ys[i]),
            "size": max(2.0, min(14.0, 2.0 + (pr or 0.0) * 1200)),
            "color": LABEL_COLORS.get(primary, "#999999"),
            "label": str(name)[:50],
            "rawLabel": tooltip,
            "group": primary,
        })
    edges = [
        {"key": f"{r['s']}->{r['e']}:{i}", "source": str(r["s"]),
         "target": str(r["e"]),
         "color": EDGE_COLORS.get(r["t"], "#cccccc"),
         "relType": r["t"], "rawType": r["t"]}
        for i, r in enumerate(raw_edges)
    ]

    node_groups = sorted(LABEL_COLORS)
    edge_types = sorted(EDGE_COLORS)
    node_boxes = "".join(
        f'<label><input type="checkbox" class="nl" value="{g}" checked> {g}</label>'
        for g in node_groups
    )
    edge_boxes = "".join(
        f'<label><input type="checkbox" class="el" value="{t}" checked> {t}</label>'
        for t in edge_types
    )

    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><link rel="icon" href="data:,"><title>reflex-self sigma view</title>
<style>body{{margin:0}} #sigma-container{{width:100vw;height:100vh;background:#111}}
#tip{{position:fixed;pointer-events:none;background:#222;color:#eee;padding:6px 9px;font:11px monospace;border-radius:4px;display:none;z-index:9;white-space:pre}}
#panel{{position:fixed;top:8px;left:8px;background:#1c1c1cdd;color:#ddd;padding:8px 10px;font:11px monospace;z-index:10;max-height:90vh;overflow:auto;border-radius:6px}}
#panel h4{{margin:4px 0;color:#aaa}} #panel label{{display:block;white-space:nowrap}} #panel .row{{display:flex;gap:8px}}</style>
</head><body>
<div id="sigma-container"></div><div id="tip"></div>
<div id="panel"><h4>NODES</h4>{node_boxes}<h4>EDGES</h4>{edge_boxes}
<div class="row" style="margin-top:6px"><button id="all">all</button><button id="none">none</button><button id="reset">reset</button></div></div>
<script type="module">
import Graph from 'https://cdn.jsdelivr.net/npm/graphology@0.25.4/+esm';
import Sigma from 'https://cdn.jsdelivr.net/npm/sigma@3.0.1/+esm';
const container = document.getElementById('sigma-container');
const tip = document.getElementById('tip');
const graph = new Graph({{multi: true, allowSelfLoops: true}});
const ND = {json.dumps(nodes, separators=(',', ':'))};
const ED = {json.dumps(edges, separators=(',', ':'))};
for (const n of ND) graph.addNode(n.key, {{x:n.x, y:n.y, size:n.size, color:n.color, label:n.label, rawLabel:n.rawLabel, group:n.group}});
for (const e of ED) graph.addEdgeWithKey(e.key, e.source, e.target, {{size:0.5, color:e.color, relType:e.relType}});
const renderer = new Sigma(graph, container, {{
  labelColor: {{attribute: 'labelColor', color: '#ffffff'}},
  renderEdgeLabels: false,
  defaultEdgeType: 'line',
  labelDensity: 0.05,
  labelGridCellSize: 120,
  labelRenderedSizeThreshold: 12,
  stagePadding: 30,
  autoRescale: true
}});
function applyFilter() {{
  const nl = new Set([...document.querySelectorAll('.nl:checked')].map(c => c.value));
  const el = new Set([...document.querySelectorAll('.el:checked')].map(c => c.value));
  graph.forEachNode((key, attr) => graph.setNodeAttribute(key, 'hidden', !nl.has(attr.group)));
  graph.forEachEdge((key, attr) => graph.setNodeAttribute(key, 'hidden', !el.has(attr.relType)));
  renderer.refresh();
}}
document.querySelectorAll('.nl,.el').forEach(c => c.addEventListener('change', applyFilter));
document.getElementById('reset').onclick = () => {{ document.querySelectorAll('.nl,.el').forEach(c => c.checked = true); applyFilter(); }};
document.getElementById('all').onclick = () => {{ document.querySelectorAll('.nl,.el').forEach(c => c.checked = true); applyFilter(); }};
document.getElementById('none').onclick = () => {{ document.querySelectorAll('.nl,.el').forEach(c => c.checked = false); applyFilter(); }};
renderer.on('enterNode', (p) => {{
  if (graph.getNodeAttribute(p.node,'hidden')) return;
  graph.setNodeAttribute(p.node, 'labelColor', '#000000');
  renderer.refresh();
  tip.style.display='block'; tip.textContent = graph.getNodeAttribute(p.node,'rawLabel') || graph.getNodeAttribute(p.node,'label');
}});
renderer.on('leaveNode', (p) => {{
  if (p.node !== undefined) {{ graph.setNodeAttribute(p.node, 'labelColor', '#ffffff'); renderer.refresh(); }}
  tip.style.display='none';
}});
renderer.getMouseCaptor().on('mousemove', (e) => {{ tip.style.left=(e.clientX+14)+'px'; tip.style.top=(e.clientY+14)+'px'; }});
</script></body></html>"""

    Path(OUT).write_text(html, encoding="utf-8")
    print(f"wrote {OUT}: {len(nodes)} nodes, {len(edges)} edges")


if __name__ == "__main__":
    main()
