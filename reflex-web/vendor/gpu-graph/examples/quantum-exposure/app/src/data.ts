/**
 * The viewer's data: gzipped tiles, the search index and package details,
 * all static files under /data.
 */

import {
  createTiledWindowSource,
  type GraphWindowSource,
  type TilePyramidManifest,
  type ViewportBounds,
} from "../../../../src/index.ts";
import { ecosystemOf, matchName, parseLine, parseShard, shardOf, type Ecosystem, type Hit } from "./search-format.ts";

import type { Detail, Meta, RawDetail, SeedFile } from "./types.ts";

export type { Detail, Ecosystem, Hit, Meta, SeedFile };

/** A data file's URL. The version is a hash of all the data (see
 *  ``vite.config.ts``): files are cached for a day, and a tile from one
 *  dataset must never be drawn with the manifest of another. */
function dataUrl(path: string): string {
  return `/data/${path}?v=${import.meta.env.VITE_DATA_VERSION}`;
}

async function getJson<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  return (await response.json()) as T;
}

/** One promise per key, dropped again if it fails so a retry can refetch. */
function memo<K, V>(cache: Map<K, Promise<V>>, key: K, load: () => Promise<V>): Promise<V> {
  let value = cache.get(key);
  if (!value) {
    value = load();
    cache.set(key, value);
    value.catch(() => cache.delete(key));
  }
  return value;
}

const metaCache = new Map<"meta", Promise<Meta>>();

export function loadMeta(): Promise<Meta> {
  return memo(metaCache, "meta", () => getJson<Meta>(dataUrl("meta.json")));
}

const manifestCache = new Map<"manifest", Promise<TilePyramidManifest>>();

function loadManifest(): Promise<TilePyramidManifest> {
  return memo(manifestCache, "manifest", () => getJson<TilePyramidManifest>(dataUrl("tiles/manifest.json")));
}

/** The box the viewer opens on, from the tile manifest. */
export async function loadHome(): Promise<ViewportBounds> {
  const manifest = await loadManifest();
  return manifest.home ?? manifest.extent;
}

export function loadSeedFile(): Promise<SeedFile> {
  return getJson<SeedFile>(dataUrl("seeds.json"));
}

/** The graph, streamed from the static tile pyramid. ``detail`` trades
 *  bytes for density: tiles per screen side. The tiles are gzipped files
 *  (the manifest says so), which the tile source inflates itself. */
export async function loadGraphSource(detail: number): Promise<GraphWindowSource> {
  return createTiledWindowSource({
    manifest: await loadManifest(),
    detail,
    // Everything in view, as deep as the node budget goes, with every edge
    // and room to keep every tile: the whole pyramid is about 33 MB.
    edgeFileLevels: 0,
    refineLevels: Infinity,
    cacheTiles: 4096,
    loadTile: async (path, signal) => {
      const response = await fetch(dataUrl(`tiles/${path}`), { signal });
      if (!response.ok) throw new Error(`Tile ${path}: HTTP ${response.status}`);
      return response.arrayBuffer();
    },
  });
}

// --- search ---------------------------------------------------------------
//
// The index is ~5,000 shards over all package names in lowercase order. A
// name lives in the last shard whose first name sorts at or before it. Short
// prefixes whose names run across many shards (``r``, ``re``, ``rea``) have
// precomputed suggestions, grouped into files by their first two characters.

interface SearchIndex {
  starts: string[];
  topFiles: Set<string>;
}

/** Shards read for a long prefix whose names run past its first shard. */
const MAX_SCAN_SHARDS = 3;
const TOP_PREFIX_LENGTH = 3;

const indexCache = new Map<"index", Promise<SearchIndex>>();
const shardCache = new Map<number, Promise<Hit[]>>();
const topCache = new Map<string, Promise<Record<string, string[]>>>();

function loadIndex(): Promise<SearchIndex> {
  return memo(indexCache, "index", () =>
    getJson<{ starts: string[]; topFiles: string[] }>(dataUrl("search/index.json")).then((raw) => ({
      starts: raw.starts,
      topFiles: new Set(raw.topFiles),
    })),
  );
}

/** Warm the index so the first keystroke does not wait for it. */
export function preloadSearch(): void {
  void loadIndex().catch(() => undefined);
}

function hex(text: string): string {
  return Array.from(new TextEncoder().encode(text), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function loadShard(shard: number): Promise<Hit[]> {
  return memo(shardCache, shard, async () => {
    const response = await fetch(dataUrl(`search/s/${shard}.txt`));
    if (!response.ok) throw new Error(`Search shard ${shard}: HTTP ${response.status}`);
    return parseShard(await response.text());
  });
}

function loadTops(fileKey: string): Promise<Record<string, string[]>> {
  return memo(topCache, fileKey, () => getJson<Record<string, string[]>>(dataUrl(`search/top/${hex(fileKey)}.json`)));
}

const byDependents = (a: Hit, b: Hit) => b.dependents - a.dependents || a.name.localeCompare(b.name);

/** Up to ``limit`` packages whose names start with ``query``, most depended
 *  on first. */
export async function suggest(query: string, limit = 8): Promise<Hit[]> {
  const key = query.trim().toLowerCase();
  if (key.length === 0) return [];
  const index = await loadIndex();
  const fileKey = key.slice(0, 2);
  if (key.length <= TOP_PREFIX_LENGTH && index.topFiles.has(fileKey)) {
    const lines = (await loadTops(fileKey))[key];
    if (lines) return lines.map(parseLine).filter((hit): hit is Hit => hit !== null).slice(0, limit);
  }
  const first = shardOf(index.starts, key);
  const shards = [first];
  for (let next = first + 1; next < index.starts.length && shards.length < MAX_SCAN_SHARDS; next += 1) {
    if (!index.starts[next].startsWith(key)) break;
    shards.push(next);
  }
  const hits = (await Promise.all(shards.map(loadShard))).flat();
  return hits
    .filter((hit) => hit.name.toLowerCase().startsWith(key))
    .sort(byDependents)
    .slice(0, limit);
}

/** Every package named ``name`` (case-insensitively), exact case first. */
export async function lookup(name: string, ecosystem?: Ecosystem): Promise<Hit[]> {
  const wanted = name.trim();
  const key = wanted.toLowerCase();
  if (key.length === 0) return [];
  const index = await loadIndex();
  return matchName(await loadShard(shardOf(index.starts, key)), wanted, ecosystem);
}

// --- details --------------------------------------------------------------

const blockCache = new Map<number, Promise<RawDetail[]>>();

export async function detail(node: number): Promise<Detail> {
  const block = (await loadMeta()).detailBlock;
  const key = Math.floor(node / block);
  const rows = await memo(blockCache, key, () => getJson<RawDetail[]>(dataUrl(`details/${key}.json`)));
  const row = rows[node - key * block];
  if (!row) throw new Error(`No details for node ${node}.`);
  const [name, eco, version, distance, dependents, deprecated, description, path] = row;
  return {
    node,
    name,
    ecosystem: ecosystemOf(eco),
    version,
    distance,
    dependents,
    deprecated,
    description,
    path: path.map(([step, stepName, x, y]) => ({ node: step, name: stepName, x, y })),
  };
}
