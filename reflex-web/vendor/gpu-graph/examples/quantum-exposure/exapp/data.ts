/**
 * The viewer's data for the Lodge app build: the same exports as
 * app/src/data.ts, answered from data compiled into the bundle.
 *
 * A Lodge app runs in a sandboxed frame that cannot fetch, so build.ts
 * writes a smaller graph (the most depended-on packages and every package on
 * their exposure paths) and a table of those packages into embedded/, as
 * gzip in base64. The builder copies this file over app/src/data.ts in the
 * app's source tree.
 */

import {
  createInMemoryWindowSource,
  decodeGraph,
  type GraphWindowSource,
  type StaticGraph,
  type ViewportBounds,
} from "../../../../src/index.ts";
import { GRAPH_CHUNKS, HOME, META, NODE_CHUNKS, SEED_FILE } from "./embedded/index.ts";
import { ecosystemOf, matchName, type Ecosystem, type Hit } from "./search-format.ts";

import type { Detail, Meta, PathStep, SeedFile } from "./types.ts";

export type { Detail, Ecosystem, Hit, Meta, SeedFile };

interface Row {
  node: number;
  name: string;
  key: string;
  ecosystem: Ecosystem;
  version: string;
  distance: number | null;
  dependents: number;
  deprecated: boolean;
  via: number | null;
}

interface Table {
  /** Sorted by lowercased name. */
  rows: Row[];
  byNode: Map<number, Row>;
}

async function inflate(chunks: readonly string[]): Promise<Uint8Array> {
  const binary = atob(chunks.join(""));
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

interface Drawn {
  graph: StaticGraph;
  /** Graph index of each node id. Ids are node numbers of the full map, so
   *  details and links agree with the public site. */
  indexOf: Map<number, number>;
}

let graphPromise: Promise<Drawn> | null = null;
let tablePromise: Promise<Table> | null = null;

function graph(): Promise<Drawn> {
  graphPromise ??= inflate(GRAPH_CHUNKS).then((bytes) => {
    const decoded = decodeGraph(bytes);
    const indexOf = new Map<number, number>();
    for (let index = 0; index < decoded.nodeCount; index += 1) indexOf.set(decoded.ids[index], index);
    return { graph: decoded, indexOf };
  });
  return graphPromise;
}

/** Columns: node, name, ecosystem (n|p), version, distance, dependents,
 *  deprecated (1|0), via node. */
function parseRow(line: string): Row | null {
  const [node, name, eco, version, distance, dependents, deprecated, via] = line.split("\t");
  if (!name || (eco !== "n" && eco !== "p")) return null;
  return {
    node: Number(node),
    name,
    key: name.toLowerCase(),
    ecosystem: ecosystemOf(eco),
    version,
    distance: distance === "" ? null : Number(distance),
    dependents: Number(dependents),
    deprecated: deprecated === "1",
    via: via === "" ? null : Number(via),
  };
}

function table(): Promise<Table> {
  tablePromise ??= inflate(NODE_CHUNKS).then((bytes) => {
    const rows = new TextDecoder()
      .decode(bytes)
      .split("\n")
      .map(parseRow)
      .filter((row): row is Row => row !== null);
    rows.sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
    return { rows, byNode: new Map(rows.map((row) => [row.node, row])) };
  });
  return tablePromise;
}

function toHit(row: Row): Hit {
  return {
    name: row.name,
    ecosystem: row.ecosystem,
    distance: row.distance,
    drawn: true,
    target: row.node,
    dependents: row.dependents,
    spam: false,
  };
}

/** The first row whose key is at or after ``key``. */
function lowerBound(rows: readonly Row[], key: string): number {
  let lo = 0;
  let hi = rows.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (rows[mid].key < key) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export function loadMeta(): Promise<Meta> {
  return Promise.resolve(META);
}

export function loadHome(): Promise<ViewportBounds> {
  return Promise.resolve(HOME);
}

export function loadSeedFile(): Promise<SeedFile> {
  return Promise.resolve(SEED_FILE);
}

/** The whole embedded graph, in memory. ``detail`` only matters for the
 *  streamed build. */
export async function loadGraphSource(_detail: number): Promise<GraphWindowSource> {
  return createInMemoryWindowSource((await graph()).graph);
}

export function preloadSearch(): void {
  void table();
}

export async function suggest(query: string, limit = 8): Promise<Hit[]> {
  const key = query.trim().toLowerCase();
  if (key.length === 0) return [];
  const { rows } = await table();
  const matches: Row[] = [];
  for (let index = lowerBound(rows, key); index < rows.length && rows[index].key.startsWith(key); index += 1) {
    matches.push(rows[index]);
  }
  return matches
    .sort((a, b) => b.dependents - a.dependents || a.name.localeCompare(b.name))
    .slice(0, limit)
    .map(toHit);
}

export async function lookup(name: string, ecosystem?: Ecosystem): Promise<Hit[]> {
  const wanted = name.trim();
  const key = wanted.toLowerCase();
  if (key.length === 0) return [];
  const { rows } = await table();
  const same: Hit[] = [];
  for (let index = lowerBound(rows, key); index < rows.length && rows[index].key === key; index += 1) {
    same.push(toHit(rows[index]));
  }
  return matchName(same, wanted, ecosystem);
}

export async function detail(node: number): Promise<Detail> {
  const [{ byNode }, drawn] = await Promise.all([table(), graph()]);
  const row = byNode.get(node);
  if (!row) throw new Error(`No details for node ${node}.`);
  const path: PathStep[] = [];
  const seen = new Set<number>();
  for (let step: Row | undefined = row; step; step = step.via === null ? undefined : byNode.get(step.via)) {
    // The builder closes every path, so a missing hop or a cycle is a bad build.
    if (seen.has(step.node)) throw new Error(`Exposure path of node ${node} loops.`);
    seen.add(step.node);
    const index = drawn.indexOf.get(step.node);
    if (index === undefined) throw new Error(`Node ${step.node} is in the table but not the graph.`);
    path.push({
      node: step.node,
      name: step.name,
      x: drawn.graph.positions[index * 2],
      y: drawn.graph.positions[index * 2 + 1],
    });
    if (step.via !== null && !byNode.has(step.via)) throw new Error(`Exposure path of node ${node} is cut.`);
  }
  return {
    node,
    name: row.name,
    ecosystem: row.ecosystem,
    version: row.version,
    distance: row.distance,
    dependents: row.dependents,
    deprecated: row.deprecated,
    description: "",
    path: row.distance === null ? path.slice(0, 1) : path,
  };
}
