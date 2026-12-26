/**
 * Assemble the Lodge app version of the quantum exposure map: a source tree
 * for a Lodge React app workspace, with a smaller graph compiled in.
 *
 *   node --experimental-strip-types examples/quantum-exposure/exapp/build.ts \
 *     <build dir> <site dir> <out dir> [--nodes 30000] [--edges 90000]
 *
 * <build dir> holds quantum-exposure.ggraph (pipeline/build.py, layout.ts),
 * <site dir> holds data/ (pipeline/tiles.ts, app_data.py). <out dir> gets the
 * tree, plus files.json mapping each path to its text for upload.
 *
 * A Lodge app runs in a sandboxed frame that cannot fetch, and its source is
 * capped at 1 MiB a file and 10 MiB in all. So the app carries the --nodes
 * most depended-on packages, every package on their exposure paths, and the
 * --edges most important edges among them. The viewer code is the public
 * site's own: the tree mirrors this repository under src/, with
 * exapp/data.ts in place of app/src/data.ts.
 */

import { mkdir, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { dirname, join, relative } from "node:path";
import { parseArgs } from "node:util";
import { gzipSync } from "node:zlib";
import { decodeGraph, encodeGraph, type StaticGraph, type TilePyramidManifest } from "../../../src/index.ts";
import type { Meta, RawDetail } from "../app/src/types.ts";

const MAX_FILE_BYTES = 1024 * 1024;
const MAX_TOTAL_BYTES = 10 * 1024 * 1024;
const MAX_FILES = 500;
// Base64 text per generated chunk file, well under the 1 MiB file cap.
const CHUNK_CHARS = 900_000;
const DECK_VERSION = "9.4.0";
const LUMA_VERSION = "9.4.2";

const repo = join(import.meta.dirname, "..", "..", "..");
const example = join(repo, "examples", "quantum-exposure");

interface NodeRow {
  node: number;
  name: string;
  eco: "n" | "p";
  version: string;
  distance: number | null;
  dependents: number;
  deprecated: boolean;
  via: number | null;
}

function fail(message: string): never {
  console.error(message);
  process.exit(2);
}

async function readDetails(siteDir: string, nodeCount: number, detailBlock: number): Promise<Map<number, NodeRow>> {
  const rows = new Map<number, NodeRow>();
  const blocks = Math.ceil(nodeCount / detailBlock);
  for (let block = 0; block < blocks; block += 1) {
    const raw = JSON.parse(await readFile(join(siteDir, "data", "details", `${block}.json`), "utf8")) as RawDetail[];
    raw.forEach(([name, eco, version, distance, dependents, deprecated, , path], offset) => {
      const node = block * detailBlock + offset;
      rows.set(node, {
        node,
        name,
        eco,
        version,
        distance,
        dependents,
        deprecated,
        via: path.length > 1 ? path[1][0] : null,
      });
    });
  }
  if (rows.size !== nodeCount) throw new Error(`details cover ${rows.size} of ${nodeCount} drawn nodes; rerun app_data.py`);
  return rows;
}

/** The top ``limit`` nodes by rank, then every node on their exposure paths. */
function selectNodes(graph: StaticGraph, details: Map<number, NodeRow>, limit: number): number[] {
  const chosen = new Set<number>();
  for (let node = 0; node < graph.nodeCount; node += 1) {
    if (graph.lodRank[node] < limit) chosen.add(node);
  }
  for (const node of [...chosen]) {
    for (let hop = details.get(node)?.via ?? null; hop !== null && !chosen.has(hop); hop = details.get(hop)?.via ?? null) {
      chosen.add(hop);
    }
  }
  return [...chosen].sort((a, b) => graph.lodRank[a] - graph.lodRank[b] || a - b);
}

function subsetGraph(graph: StaticGraph, nodes: number[], edgeLimit: number): Uint8Array {
  const n = nodes.length;
  const local = new Int32Array(graph.nodeCount).fill(-1);
  nodes.forEach((node, index) => (local[node] = index));
  const kept: Array<[number, number]> = [];
  for (let edge = 0; edge < graph.edgeCount; edge += 1) {
    const a = local[graph.edges[edge * 2]];
    const b = local[graph.edges[edge * 2 + 1]];
    if (a >= 0 && b >= 0) kept.push([a, b]);
  }
  // Nodes are in rank order, so an edge's importance is its later endpoint.
  kept.sort((x, y) => Math.max(x[0], x[1]) - Math.max(y[0], y[1]));
  const edges = kept.slice(0, edgeLimit);
  const pick = <T extends Float32Array | Uint8Array | Uint16Array>(column: T, width: number, make: (size: number) => T): T => {
    const out = make(n * width);
    nodes.forEach((node, index) => {
      for (let k = 0; k < width; k += 1) out[index * width + k] = column[node * width + k];
    });
    return out;
  };
  return encodeGraph({
    nodeCount: n,
    ids: Uint32Array.from(nodes),
    positions: pick(graph.positions, 2, (size) => new Float32Array(size)),
    lodRank: Uint32Array.from(nodes, (_, index) => index),
    radii: graph.radii ? pick(graph.radii, 1, (size) => new Float32Array(size)) : undefined,
    colors: graph.colors ? pick(Uint8Array.from(graph.colors), 4, (size) => new Uint8Array(size)) : undefined,
    categories: graph.categories
      ? graph.categories instanceof Uint16Array
        ? pick(graph.categories, 1, (size) => new Uint16Array(size))
        : pick(graph.categories, 1, (size) => new Uint8Array(size))
      : undefined,
    labels: nodes.map((node) => graph.labelAt?.(node) ?? null),
    edgeCount: edges.length,
    edges: Uint32Array.from(edges.flat()),
  });
}

function nodeTable(nodes: number[], details: Map<number, NodeRow>): string {
  return nodes
    .map((node) => {
      const row = details.get(node);
      if (!row) throw new Error(`no details for drawn node ${node}`);
      if (/[\t\n]/.test(row.name + row.version)) throw new Error(`tab or newline in ${row.name}`);
      return [
        row.node,
        row.name,
        row.eco,
        row.version,
        row.distance ?? "",
        row.dependents,
        row.deprecated ? 1 : 0,
        row.via ?? "",
      ].join("\t");
    })
    .join("\n");
}

/** gzip, base64, and split into string constants of at most CHUNK_CHARS. */
function chunks(bytes: Uint8Array): string[] {
  const text = Buffer.from(gzipSync(bytes, { level: 9 })).toString("base64");
  const out: string[] = [];
  for (let start = 0; start < text.length; start += CHUNK_CHARS) out.push(text.slice(start, start + CHUNK_CHARS));
  return out;
}

const OFFLINE_ONLY = new Set(["node.ts", join("tiled", "write.ts")]);

async function libraryFiles(): Promise<string[]> {
  const out: string[] = [];
  const walk = async (dir: string) => {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      const path = join(dir, entry.name);
      // The force layout runs offline and needs d3-force-3d, and the
      // Node-only entry writes files. The viewer imports neither.
      if (entry.isDirectory()) {
        if (relative(join(repo, "src"), path) !== "layout") await walk(path);
      } else if (entry.name.endsWith(".ts") && !OFFLINE_ONLY.has(relative(join(repo, "src"), path))) {
        out.push(relative(repo, path));
      }
    }
  };
  await walk(join(repo, "src"));
  return out.sort();
}

function markup(indexHtml: string): string {
  const body = /<body>([\s\S]*)<\/body>/.exec(indexHtml)?.[1];
  if (!body) throw new Error("app/index.html has no <body>");
  // Links cannot open from the Lodge frame, so the corner links go. The
  // summary names the full map's address instead.
  const html = body
    .replace(/<nav class="corner"[\s\S]*?<\/nav>/, "")
    .replace(/<script[\s\S]*?<\/script>/g, "")
    .trim();
  if (html.includes("<nav") || html.includes("<script")) throw new Error("markup still has a nav or script");
  return html;
}

async function main(): Promise<void> {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: { nodes: { type: "string", default: "30000" }, edges: { type: "string", default: "90000" } },
  });
  const [buildDir, siteDir, outDir] = positionals;
  if (!buildDir || !siteDir || !outDir) fail("usage: build.ts <build dir> <site dir> <out dir> [--nodes N] [--edges M]");
  const nodeLimit = Number(values.nodes);
  const edgeLimit = Number(values.edges);
  if (!(nodeLimit > 0) || !(edgeLimit >= 0)) fail("--nodes and --edges must be positive numbers");

  const meta = JSON.parse(await readFile(join(siteDir, "data", "meta.json"), "utf8")) as Meta;
  const graph = decodeGraph(new Uint8Array(await readFile(join(buildDir, "quantum-exposure.ggraph"))));
  const details = await readDetails(siteDir, graph.nodeCount, meta.detailBlock);
  const nodes = selectNodes(graph, details, nodeLimit);
  const graphChunks = chunks(subsetGraph(graph, nodes, edgeLimit));
  const nodeChunks = chunks(new TextEncoder().encode(nodeTable(nodes, details)));

  const seeds = JSON.parse(await readFile(join(siteDir, "data", "seeds.json"), "utf8"));
  const manifest = JSON.parse(await readFile(join(siteDir, "data", "tiles", "manifest.json"), "utf8")) as TilePyramidManifest;
  const home = manifest.home ?? manifest.extent;

  const files = new Map<string, string>();
  const embedded = "src/examples/quantum-exposure/app/src/embedded";
  const constant = (name: string, value: string, type = "") => `export const ${name}${type ? `: ${type}` : ""} = ${value};\n`;
  graphChunks.forEach((chunk, index) => files.set(`${embedded}/graph-${index}.ts`, constant("CHUNK", JSON.stringify(chunk))));
  nodeChunks.forEach((chunk, index) => files.set(`${embedded}/nodes-${index}.ts`, constant("CHUNK", JSON.stringify(chunk))));
  const imports = [
    ...graphChunks.map((_, index) => `import { CHUNK as graph${index} } from "./graph-${index}.ts";`),
    ...nodeChunks.map((_, index) => `import { CHUNK as nodes${index} } from "./nodes-${index}.ts";`),
  ];
  files.set(
    `${embedded}/index.ts`,
    [
      "// Generated by examples/quantum-exposure/exapp/build.ts. Do not edit.",
      'import type { ViewportBounds } from "../../../../../src/index.ts";',
      'import type { Meta, SeedFile } from "../data.ts";',
      ...imports,
      "",
      constant("GRAPH_CHUNKS", `[${graphChunks.map((_, index) => `graph${index}`).join(", ")}]`).trimEnd(),
      constant("NODE_CHUNKS", `[${nodeChunks.map((_, index) => `nodes${index}`).join(", ")}]`).trimEnd(),
      constant("META", JSON.stringify({ ...meta, subset: { drawnNodes: nodes.length } }, null, 1), "Meta").trimEnd(),
      constant("SEED_FILE", JSON.stringify({ seeds: seeds.seeds }, null, 1), "SeedFile").trimEnd(),
      constant("HOME", JSON.stringify(home), "ViewportBounds").trimEnd(),
      "",
    ].join("\n"),
  );

  for (const path of await libraryFiles()) files.set(`src/${path}`, await readFile(join(repo, path), "utf8"));
  files.set("src/examples/quantum-exposure/pipeline/exposure.ts", await readFile(join(example, "pipeline", "exposure.ts"), "utf8"));
  for (const name of ["main.ts", "edges.ts", "flight.ts", "seeds.ts", "search-format.ts", "types.ts", "style.css"]) {
    files.set(`src/examples/quantum-exposure/app/src/${name}`, await readFile(join(example, "app", "src", name), "utf8"));
  }
  files.set("src/examples/quantum-exposure/app/src/data.ts", await readFile(join(example, "exapp", "data.ts"), "utf8"));
  const page = markup(await readFile(join(example, "app", "index.html"), "utf8"));
  files.set(
    "src/mount.ts",
    [
      "// Generated by examples/quantum-exposure/exapp/build.ts from app/index.html.",
      "// The viewer finds its elements by id, so they exist before it starts.",
      `const MARKUP = ${JSON.stringify(page)};`,
      `const root = document.getElementById("root") ?? document.body;`,
      "root.innerHTML = MARKUP;",
      "",
    ].join("\n"),
  );
  files.set(
    "src/main.tsx",
    [
      "// The Lodge app entry. Import order matters: the page markup first, then",
      "// the viewer, the same one quantum.lodgelabs.ai runs.",
      'import "./mount.ts";',
      'import "./examples/quantum-exposure/app/src/main.ts";',
      "",
    ].join("\n"),
  );
  files.set(
    "package.json",
    `${JSON.stringify(
      {
        name: "quantum-exposure-map",
        private: true,
        type: "module",
        dependencies: { "@deck.gl/core": DECK_VERSION, "@deck.gl/layers": DECK_VERSION, "@luma.gl/engine": LUMA_VERSION },
      },
      null,
      2,
    )}\n`,
  );

  let total = 0;
  for (const [path, text] of files) {
    const bytes = Buffer.byteLength(text, "utf8");
    if (bytes > MAX_FILE_BYTES) throw new Error(`${path} is ${bytes} bytes, over the 1 MiB file cap`);
    total += bytes;
  }
  if (total > MAX_TOTAL_BYTES) throw new Error(`source is ${total} bytes, over the 10 MiB cap; lower --nodes or --edges`);
  if (files.size > MAX_FILES) throw new Error(`${files.size} files, over the ${MAX_FILES}-file cap`);

  await rm(outDir, { recursive: true, force: true });
  for (const [path, text] of files) {
    await mkdir(dirname(join(outDir, path)), { recursive: true });
    await writeFile(join(outDir, path), text);
  }
  await writeFile(join(outDir, "files.json"), JSON.stringify(Object.fromEntries(files)));
  console.error(
    `exapp: ${nodes.length} nodes (${nodeLimit} by rank plus their paths), ` +
      `${files.size} files, ${(total / 1024 / 1024).toFixed(2)} MiB of source`,
  );
}

main().catch((error: unknown) => {
  console.error(error instanceof Error ? (error.stack ?? error.message) : String(error));
  process.exit(1);
});
