/**
 * A window source that streams a static tile pyramid: a manifest and
 * ``level/x/y.ggtile`` files, served from any static host or CDN.
 *
 * For a requested box it picks the level whose tiles are a fraction of the
 * box, loads the occupied tiles that overlap the box at that level and every
 * level above it, and answers with the lowest-ranked nodes inside the box and
 * the edges among them. Tiles are cached and shared between windows, and a
 * tile already being fetched is never fetched twice.
 *
 * The top few levels, the anchor levels, are loaded whole whatever the box.
 * They hold the most important nodes, which is where most edges lead: an
 * obscure package depends on a popular one, and a layout puts the popular
 * one in the core, far from its dependents. An edge from a node in the box to
 * an anchor outside it brings the anchor into the window, so a close view
 * still shows where its nodes' edges go.
 *
 * Every window is a cut by rank: the box's nodes down to one rank, and none
 * below it. A tile holds at most ``tileCapacity`` nodes, so a dense tile holds
 * only its most important ones while a sparse tile at the same level holds
 * everything in its square. Drawing what the tiles hold would show a hard
 * line along each tile border, with obscure nodes on the sparse side and
 * none on the dense side. So the cut is the deepest rank every tile in the
 * box holds in full, and where a dense tile would make that cut shallow, its
 * children are loaded too, a few levels at most, as far as ``maxNodes``
 * allows.
 */

import type { ViewportBounds } from "../bounds.ts";
import type { GraphWindow, GraphWindowRequest, GraphWindowSource } from "../streaming/source.ts";
import {
  tileCode,
  tileEdgesPath,
  tileIndex,
  tilePath,
  tileXY,
  type TilePyramidManifest,
} from "./build.ts";
import { assertManifest, inflateGzip } from "./files.ts";
import { boxTileOf, reachOf } from "./rankCut.ts";
import { decodeTile, decodeTileEdges, withTileEdges, type GraphTile } from "./format.ts";

export { inflateGzip } from "./files.ts";

export interface TiledWindowSourceOptions {
  manifest: TilePyramidManifest;
  /** Fetch one file's bytes as stored, given its path under the pyramid:
   *  ``level/x/y.ggtile`` or ``level/x/y.edges.ggtile``, with ``.gz``
   *  appended when the manifest's ``encoding`` is ``"gzip"``. The source
   *  inflates gzipped bytes itself. Bytes that a server already inflated
   *  (sent with ``Content-Encoding: gzip``) are accepted as they are. */
  loadTile: (path: string, signal: AbortSignal) => Promise<ArrayBuffer>;
  /** Load a tile's overflow edges once the view is this many levels deeper
   *  than the tile, or at the pyramid's deepest level. Default 2.
   *  0 always loads them, so a window with the budget for it
   *  holds every edge between its nodes. */
  edgeFileLevels?: number;
  /** How many tiles of the chosen level should span the requested box's
   *  shorter side. Higher loads finer tiles sooner. Default 3. */
  detail?: number;
  /** How many levels below the box's level a window may load to fill
   *  ``maxNodes``. Each is one more round of fetches. Default 3. With
   *  ``Infinity`` a window holds every node in its box that ``maxNodes`` and
   *  ``cacheTiles`` have room for. */
  refineLevels?: number;
  /** Levels loaded whole for every window, 0 through this, so edges from
   *  the box to their most important ends can be drawn. An anchor such an
   *  edge reaches joins the window while it has room under ``maxNodes``.
   *  Default 2, at most 21 tiles. -1 turns it off. */
  anchorLevels?: number;
  /** Most decoded tiles kept. Default 384. */
  cacheTiles?: number;
}

export interface TiledWindowSource extends GraphWindowSource {
  /** The level a box would be answered at. */
  levelFor(bounds: ViewportBounds): number;
  /** Tiles decoded and held right now. */
  cachedTileCount(): number;
}

/** Fetch a manifest and build a source that loads tiles relative to it.
 *  Gzip-encoded pyramids are inflated in the browser, so their files can be
 *  served as plain bytes with no ``Content-Encoding``. */
export async function loadTiledWindowSource(
  manifestUrl: string,
  options: Omit<TiledWindowSourceOptions, "manifest" | "loadTile"> & {
    fetch?: typeof fetch;
  } = {},
): Promise<TiledWindowSource> {
  const fetcher = options.fetch ?? fetch;
  const response = await fetcher(manifestUrl);
  if (!response.ok) throw new Error(`Tile manifest ${manifestUrl}: HTTP ${response.status}`);
  const manifest = (await response.json()) as TilePyramidManifest;
  const base = new URL(".", new URL(manifestUrl, globalThis.location?.href ?? "http://localhost/"));
  return createTiledWindowSource({
    ...options,
    manifest,
    loadTile: async (path, signal) => {
      const tile = await fetcher(new URL(path, base), { signal });
      if (!tile.ok) throw new Error(`Tile ${path}: HTTP ${tile.status}`);
      return tile.arrayBuffer();
    },
  });
}

/** First edge slot of each tile-local owner, so a node's edges are a range.
 *  Built once per decoded tile. */
const ownerStartCache = new WeakMap<GraphTile, Uint32Array>();
function ownerStarts(tile: GraphTile): Uint32Array {
  let starts = ownerStartCache.get(tile);
  if (!starts) {
    starts = new Uint32Array(tile.nodeCount + 1);
    for (let edge = 0; edge < tile.edgeCount; edge += 1) starts[tile.edgeOwner[edge] + 1] += 1;
    for (let local = 0; local < tile.nodeCount; local += 1) starts[local + 1] += starts[local];
    ownerStartCache.set(tile, starts);
  }
  return starts;
}

function abortError(): DOMException {
  return new DOMException("The window request was aborted.", "AbortError");
}

export function createTiledWindowSource(options: TiledWindowSourceOptions): TiledWindowSource {
  const { manifest } = options;
  assertManifest(manifest);
  const encoding = manifest.encoding;
  const detail = options.detail ?? 3;
  const cacheLimit = options.cacheTiles ?? 384;
  const edgeFileLevels = options.edgeFileLevels ?? 2;
  const refineLevels = options.refineLevels ?? 3;
  const anchorLevels = Math.min(manifest.maxLevel, options.anchorLevels ?? 2);
  const occupied = manifest.tiles.map((codes) => new Set(codes));
  const withEdgeFile = manifest.edgeFiles.map((codes) => new Set(codes));
  const cache = new Map<string, GraphTile>();
  const pending = new Map<string, { promise: Promise<GraphTile>; controller: AbortController; waiting: number }>();

  const levelFor = (bounds: ViewportBounds) => {
    const side = Math.max(1e-9, Math.min(bounds.maxX - bounds.minX, bounds.maxY - bounds.minY));
    // The tolerance keeps a box exactly one tile wide at that tile's level.
    const level = Math.ceil(Math.log2((manifest.size * detail) / side) - 1e-6);
    return Math.min(manifest.maxLevel, Math.max(0, level));
  };

  const remember = (path: string, tile: GraphTile) => {
    cache.delete(path);
    cache.set(path, tile);
    while (cache.size > cacheLimit) {
      const oldest = cache.keys().next().value;
      if (oldest === undefined) break;
      cache.delete(oldest);
    }
  };

  /** One shared fetch per tile. It is aborted only when every window that
   *  asked for it has been aborted, so a pan never cancels a tile the next
   *  window also needs. */
  const shared = (
    key: string,
    signal: AbortSignal | undefined,
    load: (signal: AbortSignal) => Promise<GraphTile>,
  ): Promise<GraphTile> => {
    const cached = cache.get(key);
    if (cached) {
      remember(key, cached);
      return Promise.resolve(cached);
    }
    let entry = pending.get(key);
    if (!entry) {
      const controller = new AbortController();
      const promise = load(controller.signal)
        .then((tile) => {
          remember(key, tile);
          return tile;
        })
        .finally(() => {
          if (pending.get(key) === entry) pending.delete(key);
        });
      entry = { promise, controller, waiting: 0 };
      pending.set(key, entry);
    }
    const job = entry;
    job.waiting += 1;
    return new Promise<GraphTile>((resolve, reject) => {
      const onAbort = () => {
        job.waiting -= 1;
        if (job.waiting === 0) {
          // Forget it now, so a window asking for this tile next starts a
          // fresh fetch instead of joining one that is being cancelled.
          if (pending.get(key) === job) pending.delete(key);
          job.controller.abort();
        }
        reject(abortError());
      };
      if (signal?.aborted) return onAbort();
      signal?.addEventListener("abort", onAbort, { once: true });
      job.promise.then(
        (tile) => {
          signal?.removeEventListener("abort", onAbort);
          job.waiting -= 1;
          resolve(tile);
        },
        (error: unknown) => {
          signal?.removeEventListener("abort", onAbort);
          job.waiting -= 1;
          reject(error);
        },
      );
    });
  };

  interface TileRef {
    z: number;
    x: number;
    y: number;
    path: string;
    edgesPath: string | null;
  }

  /** A stored file's bytes, inflated when the pyramid is gzip-encoded. */
  const loadFile = async (path: string, signal: AbortSignal): Promise<ArrayBuffer | Uint8Array> => {
    const bytes = await options.loadTile(path, signal);
    return encoding === "gzip" ? inflateGzip(bytes) : bytes;
  };

  const nodeTile = (ref: TileRef, signal: AbortSignal | undefined) =>
    shared(ref.path, signal, async (inner) => decodeTile(await loadFile(ref.path, inner)));

  /** The tile with its edge file merged in, when it has one. */
  const fullTile = (ref: TileRef, signal: AbortSignal | undefined): Promise<GraphTile> => {
    const edgesPath = ref.edgesPath;
    if (!edgesPath) return nodeTile(ref, signal);
    return shared(`${ref.path}+edges`, signal, async (inner) => {
      const [tile, bytes] = await Promise.all([
        nodeTile(ref, inner),
        loadFile(edgesPath, inner),
      ]);
      return withTileEdges(tile, decodeTileEdges(bytes, tile.nodeCount));
    });
  };

  /** The tile x and y ranges, inclusive, that ``bounds`` covers at level
   *  ``z``. */
  const tileRange = (bounds: ViewportBounds, z: number) => ({
    x0: tileIndex(bounds.minX, manifest.originX, manifest.size, z),
    x1: tileIndex(bounds.maxX, manifest.originX, manifest.size, z),
    y0: tileIndex(bounds.minY, manifest.originY, manifest.size, z),
    y1: tileIndex(bounds.maxY, manifest.originY, manifest.size, z),
  });

  const everyEdgeFile = edgeFileLevels <= 0;

  /** Tile ``z/x/y``, with its edge file when ``withEdges`` and it has one. */
  const tileRef = (z: number, x: number, y: number, withEdges: boolean): TileRef => {
    const edges = withEdges && withEdgeFile[z]?.has(tileCode(z, x, y));
    return {
      z,
      x,
      y,
      path: tilePath(z, x, y, encoding),
      edgesPath: edges ? tileEdgesPath(z, x, y, encoding) : null,
    };
  };

  const tilesFor = (bounds: ViewportBounds, level: number): TileRef[] => {
    const refs: TileRef[] = [];
    for (let z = 0; z <= level; z += 1) {
      // At the deepest level there is no closer view left to load them for.
      const withEdges = everyEdgeFile || level === manifest.maxLevel || level - z >= edgeFileLevels;
      const { x0, x1, y0, y1 } = tileRange(bounds, z);
      for (let x = x0; x <= x1; x += 1) {
        for (let y = y0; y <= y1; y += 1) {
          if (occupied[z]?.has(tileCode(z, x, y))) refs.push(tileRef(z, x, y, withEdges));
        }
      }
    }
    return refs;
  };

  /** The occupied children of tile ``ref`` that overlap ``bounds``. */
  const childrenIn = (ref: TileRef, bounds: ViewportBounds): TileRef[] => {
    const z = ref.z + 1;
    if (z > manifest.maxLevel) return [];
    const { x0, x1, y0, y1 } = tileRange(bounds, z);
    const children: TileRef[] = [];
    for (let x = ref.x * 2; x <= ref.x * 2 + 1; x += 1) {
      for (let y = ref.y * 2; y <= ref.y * 2 + 1; y += 1) {
        if (x < x0 || x > x1 || y < y0 || y > y1) continue;
        if (occupied[z]?.has(tileCode(z, x, y))) children.push(tileRef(z, x, y, everyEdgeFile));
      }
    }
    return children;
  };

  /** A deepest loaded tile of the box, its children inside the box, and the
   *  deepest rank it holds every node of there. Nodes go to the coarsest
   *  tile with room, most important first, so once a tile is full the rest
   *  of its square goes deeper: it holds everything down to its last node's
   *  rank. With no deeper tile inside the box, it holds everything there. */
  const leafOf = (ref: TileRef, tile: GraphTile, bounds: ViewportBounds) => {
    const children = childrenIn(ref, bounds);
    // A tile with no nodes holds nothing back. Builders never write one, but
    // a corrupt file must not turn the cut into NaN.
    const full = children.length > 0 && tile.nodeCount > 0;
    return { children, held: full ? tile.lodRank[tile.nodeCount - 1] : Infinity };
  };

  /** The box's tiles, the last rank its window takes, and whether it leaves
   *  nodes out. Starts from the tiles at ``level`` and their ancestors.
   *  While the cut is shallower than ``budget`` nodes would reach, the tiles
   *  that hold it there are replaced by their children inside the box, for
   *  at most ``refineLevels`` levels and while the box's tiles and the
   *  anchors still fit in the tile cache. */
  const loadBox = async (bounds: ViewportBounds, level: number, budget: number, signal: AbortSignal | undefined) => {
    const refs = tilesFor(bounds, level);
    const tiles = await Promise.all(refs.map((ref) => fullTile(ref, signal)));
    const boxTiles = tiles.map((tile) => boxTileOf(tile, bounds));
    let leaves = refs.flatMap((ref, index) => (ref.z === level ? [leafOf(ref, tiles[index], bounds)] : []));
    for (let round = 0; ; round += 1) {
      if (signal?.aborted) throw abortError();
      let cut = Infinity;
      for (const leaf of leaves) cut = Math.min(cut, leaf.held);
      const reach = reachOf(boxTiles, budget);
      const deepen = leaves.filter((leaf) => leaf.held < reach);
      const childRefs = deepen.flatMap((leaf) => leaf.children);
      const fits = boxTiles.length + childRefs.length + anchorTiles.length <= cacheLimit;
      if (cut >= reach || round >= refineLevels || !fits) {
        // A finite cut means a tile in the box left nodes to deeper tiles:
        // an occupied deeper tile always has an occupied parent.
        return { boxTiles, lastRank: Math.min(cut, reach - 1), hasMore: cut !== Infinity || reach !== Infinity };
      }
      const kept = leaves.filter((leaf) => leaf.held >= reach);
      const children = await Promise.all(childRefs.map((ref) => fullTile(ref, signal)));
      boxTiles.push(...children.map((tile) => boxTileOf(tile, bounds)));
      leaves = [...kept, ...childRefs.map((ref, index) => leafOf(ref, children[index], bounds))];
    }
  };

  /** Every occupied tile of the anchor levels, with node files only: edge
   *  ends are looked up in them, their own edges come with the box. */
  const anchorTiles: TileRef[] = [];
  for (let z = 0; z <= anchorLevels; z += 1) {
    for (const code of manifest.tiles[z] ?? []) {
      const { x, y } = tileXY(z, code);
      anchorTiles.push(tileRef(z, x, y, false));
    }
  }

  /** Anchor nodes by id, as ``tile * 2^32 + local`` into ``tiles``: one
   *  number per anchor rather than an object. Built once, and again only if
   *  an anchor tile was evicted and loaded anew. */
  let anchorIndex: { tiles: GraphTile[]; byId: Map<number, number> } | null = null;
  const anchorsById = (tiles: GraphTile[]) => {
    if (anchorIndex && anchorIndex.tiles.every((tile, index) => tile === tiles[index])) {
      return anchorIndex;
    }
    const byId = new Map<number, number>();
    tiles.forEach((tile, index) => {
      for (let local = 0; local < tile.nodeCount; local += 1) byId.set(tile.ids[local], index * 2 ** 32 + local);
    });
    anchorIndex = { tiles, byId };
    return anchorIndex;
  };

  const fetchWindow = async ({ bounds, maxNodes, maxEdges, signal }: GraphWindowRequest): Promise<GraphWindow> => {
    if (signal?.aborted) throw abortError();
    const level = levelFor(bounds);
    const budget = Math.max(0, Math.floor(maxNodes));
    const [{ boxTiles, lastRank, hasMore }, anchors] = await Promise.all([
      loadBox(bounds, level, budget, signal),
      Promise.all(anchorTiles.map((ref) => nodeTile(ref, signal))),
    ]);
    if (signal?.aborted) throw abortError();
    const anchorIndexNow = anchorsById(anchors);

    // The box's nodes down to the last rank taken, by global rank. Each
    // tile's are already in rank order, so each stops at the first past it.
    const candidates: Array<{ tile: GraphTile; local: number; rank: number }> = [];
    for (const { tile, inBox } of boxTiles) {
      for (const local of inBox) {
        const rank = tile.lodRank[local];
        if (rank > lastRank) break;
        candidates.push({ tile, local, rank });
      }
    }
    candidates.sort((a, b) => a.rank - b.rank);
    const count = candidates.length;

    // The drawn nodes: the box's first, then the anchors that its edges reach.
    const chosen: Array<{ tile: GraphTile; local: number }> = candidates.slice(0, count);
    const windowIndexOfId = new Map<number, number>();
    for (let index = 0; index < count; index += 1) {
      const { tile, local } = chosen[index];
      windowIndexOfId.set(tile.ids[local], index);
    }

    // Edges owned by a drawn node whose other end is drawn too, or is an
    // anchor, which then joins the window while the node budget allows. Most
    // important owners first, so a tight edge budget keeps the hubs' edges.
    const edgeBudget = Math.max(0, Math.floor(maxEdges));
    const edgeOut: number[] = [];
    for (let index = 0; index < count && edgeOut.length < edgeBudget * 2; index += 1) {
      const { tile, local } = chosen[index];
      const starts = ownerStarts(tile);
      for (let edge = starts[local]; edge < starts[local + 1]; edge += 1) {
        const otherId = tile.edgeOther[edge];
        // A self-loop draws nothing. Pyramids built by an older gpu-graph
        // still hold them.
        if (otherId === tile.ids[local]) continue;
        let other = windowIndexOfId.get(otherId);
        if (other === undefined) {
          const anchor = anchorIndexNow.byId.get(otherId);
          if (anchor === undefined || chosen.length >= budget) continue;
          other = chosen.length;
          const slot = Math.floor(anchor / 2 ** 32);
          chosen.push({ tile: anchorIndexNow.tiles[slot], local: anchor - slot * 2 ** 32 });
          windowIndexOfId.set(otherId, other);
        }
        edgeOut.push(index, other);
        if (edgeOut.length >= edgeBudget * 2) break;
      }
    }

    const total = chosen.length;
    const ids = new Uint32Array(total);
    const positions = new Float32Array(total * 2);
    const anyTile = boxTiles[0]?.tile ?? anchors[0];
    const radii = anyTile?.radii ? new Float32Array(total) : undefined;
    const colors = anyTile?.colors ? new Uint8ClampedArray(total * 4) : undefined;
    const categories = anyTile?.categories ? new Uint16Array(total) : undefined;
    for (let index = 0; index < total; index += 1) {
      const { tile, local } = chosen[index];
      ids[index] = tile.ids[local];
      positions[index * 2] = tile.positions[local * 2];
      positions[index * 2 + 1] = tile.positions[local * 2 + 1];
      if (radii && tile.radii) radii[index] = tile.radii[local];
      if (colors && tile.colors) colors.set(tile.colors.subarray(local * 4, local * 4 + 4), index * 4);
      if (categories && tile.categories) categories[index] = tile.categories[local];
    }

    // The window is cached by the renderer, so it keeps only what is drawn.
    const labelAt = anyTile?.labelAt
      ? (index: number) => {
          const candidate = chosen[index];
          return candidate?.tile.labelAt?.(candidate.local) ?? null;
        }
      : undefined;
    return {
      nodeCount: total,
      ids,
      positions,
      radii,
      colors,
      categories,
      labelAt,
      edgeCount: edgeOut.length / 2,
      edges: Uint32Array.from(edgeOut),
      hasMore,
      isComplete: !hasMore && everyEdgeFile && edgeOut.length < edgeBudget * 2,
    };
  };

  return {
    // The home box, when the pyramid has one, is where a viewer opens.
    extent: async () => manifest.home ?? manifest.extent,
    fetchWindow,
    levelFor,
    cachedTileCount: () => cache.size,
  };
}
