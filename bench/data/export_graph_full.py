"""Export the ENTIRE reflex-self snapshot (all labels, all edge types)
to a self-contained interactive HTML viewer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

SNAP = "data/relate/reflex-self.rl"
OUT = "data/relate/reflex-self-full-graph.html"

LABEL_COLORS = {
    "Function": "#4e79a7",
    "Class": "#f28e2b",
    "Variable": "#e15759",
    "Module": "#76b7b2",
    "File": "#59a14f",
    "Chunk": "#edc948",
    "ExternalFunction": "#b07aa1",
    "ExternalClass": "#ff9da7",
    "Repository": "#8cd17d",
    "ReflexRevision": "#bab0ac",
}
EDGE_COLORS = {
    "CALLS": "#4e79a7",
    "CALLS_EXTERNAL": "#b07aa1",
    "CONTAINS": "#d4d4d4",
    "CHUNK_OF": "#edc948",
    "REFERENCES": "#59a14f",
    "REFERENCES_EXTERNAL": "#86bcb6",
    "IMPORTS": "#f28e2b",
    "INSTANTIATES": "#e15759",
    "DECLARES": "#9c755f",
    "DECORATED_BY": "#d37295",
    "RAISES": "#499894",
    "INHERITS": "#8cd17d",
    "OVERRIDES": "#bab0ac",
    "EVAL_TYPE": "#ffbe7d",
}


def main() -> None:
    import relate

    db = relate.connect(SNAP)
    nodes = []
    for row in db.execute(
        """
        MATCH (n)
        RETURN id(n) AS nid, labels(n) AS labels, properties(n) AS props
        """
    ):
        r = dict(row)
        props = r["props"] or {}
        labels = r["labels"] or []
        primary = labels[0] if labels else "?"
        name = props.get("name") or props.get("qualified_name") or props.get("path") or str(r["nid"])
        path = props.get("path") or ""
        line = props.get("line_number")
        loc = f"{path}:{line}" if path and line is not None else path
        pr = props.get("pagerank")
        extra = ""
        if pr is not None:
            extra = (f"\\npagerank={pr:.5f} dagLevel={props.get('dagLevel')} "
                     f"core={props.get('core')} louvain={props.get('louvain')}")
        nodes.append({
            "id": r["nid"],
            "label": str(name)[:60],
            "title": f"{primary} {name}\\n{loc}{extra}",
            "group": primary,
            "value": max(2.0, min(30.0, 2.0 + (pr or 0) * 3000)),
        })
    edges = []
    for row in db.execute(
        "MATCH (a)-[r]->(b) RETURN id(a) AS s, id(b) AS e, type(r) AS t"
    ):
        edges.append({"from": row["s"], "to": row["e"], "label": row["t"],
                      "color": {"color": EDGE_COLORS.get(row["t"], "#ccc"), "opacity": 0.35},
                      "title": row["t"]})
    db.close()

    groups = sorted({nd["group"] for nd in nodes})
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>reflex-self FULL graph</title>
<script src="https://unpkg.com/vis-network/standalone/umd/vis-network.min.js"></script>
<style>body{{margin:0;font-family:sans-serif}} #info{{position:fixed;top:8px;left:8px;background:#fffdd0;padding:6px 10px;font-size:12px;z-index:9;max-width:70vw}}</style>
</head><body>
<div id="info">reflex-self FULL graph — {len(nodes)} nodes / {len(edges)} edges — node color=label, edge color=type, size=pagerank (analytic nodes only) — {', '.join(groups)}</div>
<div id="graph" style="width:100vw;height:100vh"></div>
<script>
const nodes = new vis.DataSet({json.dumps(nodes, separators=(',', ':'))});
const edges = new vis.DataSet({json.dumps(edges, separators=(',', ':'))});
const options = {{
  physics: {{solver: 'barnesHut', barnesHut: {{gravitationalConstant: -3000, centralGravity: 0.3, springLength: 90, springConstant: 0.04, damping: 0.09}}, stabilization: {{iterations: 250, updateInterval: 25}}}},
  nodes: {{shape: 'dot', font: {{size: 8, face: 'monospace', strokeWidth: 2, strokeColor: '#ffffff'}}, borderWidth: 1}},
  edges: {{width: 0.4, smooth: {{type: 'continuous'}}}},
  interaction: {{hover: true, tooltipDelay: 80, navigationButtons: true, keyboard: true}},
  groups: {{}}
}};
// per-label group styling
const labelColors = {json.dumps(LABEL_COLORS, separators=(',', ':'))};
for (const [k, c] of Object.entries(labelColors)) {{
  options.groups[k] = {{color: {{background: c, border: '#333', highlight: {{background: '#fff', border: '#000'}}}}}};
}}
new vis.Network(document.getElementById('graph'), {{nodes, edges}}, options);
</script></body></html>"""

    Path(OUT).write_text(html, encoding="utf-8")
    print(f"wrote {OUT}: {len(nodes)} nodes, {len(edges)} edges, {len(groups)} labels")


if __name__ == "__main__":
    main()
