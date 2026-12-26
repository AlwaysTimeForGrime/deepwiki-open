/**
 * Cut a laid-out graph into a static tile pyramid (see ``format.ts``).
 *
 * Nodes are placed in rank order, each into the coarsest tile along its
 * quadtree path that has not yet reached ``tileCapacity``. So level 0 holds
 * the ``tileCapacity`` most important nodes of the whole graph, each level-1
 * tile the next most important nodes of its quarter, and so on. A view at any
 * zoom needs only the tiles that overlap it at its own level and above, and
 * what it gets back is the same "most important nodes in this box" a server
 * would answer, cut at tile granularity.
 */

import type { ViewportBounds } from "../bounds.ts";
import { boundsOfPositions } from "../bounds.ts";
import { rankOrder, type StaticGraph } from "../streaming/source.ts";
import { encodeTile, encodeTileEdges } from "./format.ts";

/** How tile and edge files are stored. ``"gzip"``: each file is gzipped and
 *  named with a ``.gz`` suffix, and the reader inflates it itself. */
export type TileEncoding = "gzip";

export interface TilePyramidManifest {
  format: "gpu-graph-tiles";
  version: 1;
  nodeCount: number;
  edgeCount: number;
  /** Bounding box of every node. */
  extent: ViewportBounds;
  /** The box a viewer opens on, when it should not be the whole extent. */
  home?: ViewportBounds;
  /** Absent when the files are stored as plain ``.ggtile`` bytes. */
  encoding?: TileEncoding;
  /** The root tile: a square with its lower corner at ``originX, originY``. */
  originX: number;
  originY: number;
  size: number;
  tileCapacity: number;
  /** Most edges kept inside a tile file; the rest are in its edge file. */
  inlineEdges: number;
  maxLevel: number;
  /** Per level, the occupied tiles as ``x * 2^level + y``, ascending. A
   *  missing tile is empty and is never requested. */
  tiles: number[][];
  /** Per level, the tiles that also have an edge file, same encoding. */
  edgeFiles: number[][];
}

export interface TilePyramidOptions {
  /** Most nodes a tile takes before the next node goes a level deeper.
   *  Tiles at ``maxLevel`` take everything left. Default 4,096. */
  tileCapacity?: number;
  /** Deepest level. Default 14. */
  maxLevel?: number;
  /** Most edges kept in a tile file, those of its most important nodes.
   *  The rest go to the tile's edge file. Default 8,192. */
  inlineEdges?: number;
  /** Recorded as the manifest's ``home``: the box a viewer opens on. */
  home?: ViewportBounds;
}

/** A graph to cut into tiles. Without ``ids``, each node's id is its index. */
export type TilePyramidInput = Omit<StaticGraph, "ids"> & { ids?: Uint32Array };

export interface BuiltTile {
  level: number;
  x: number;
  y: number;
  bytes: Uint8Array;
  /** The overflow edges, when the tile had more than ``inlineEdges``. */
  edgeBytes: Uint8Array | null;
}

export interface TilePyramid {
  manifest: TilePyramidManifest;
  tiles: BuiltTile[];
}

function encodingSuffix(encoding: TileEncoding | undefined): string {
  return encoding === "gzip" ? ".gz" : "";
}

/** The path of a tile under a pyramid's root: ``level/x/y.ggtile``, with
 *  ``.gz`` appended for a gzip-encoded pyramid. */
export function tilePath(level: number, x: number, y: number, encoding?: TileEncoding): string {
  return `${level}/${x}/${y}.ggtile${encodingSuffix(encoding)}`;
}

/** The path of a tile's overflow edges: ``level/x/y.edges.ggtile``, with
 *  ``.gz`` appended for a gzip-encoded pyramid. */
export function tileEdgesPath(level: number, x: number, y: number, encoding?: TileEncoding): string {
  return `${level}/${x}/${y}.edges.ggtile${encodingSuffix(encoding)}`;
}

export function tileCode(level: number, x: number, y: number): number {
  return x * 2 ** level + y;
}

/** The tile x and y of a ``tileCode`` at ``level``. */
export function tileXY(level: number, code: number): { x: number; y: number } {
  const side = 2 ** level;
  const x = Math.floor(code / side);
  return { x, y: code - x * side };
}

/** Tile x or y of a coordinate at a level, clamped into the pyramid. */
export function tileIndex(value: number, origin: number, size: number, level: number): number {
  const count = 2 ** level;
  const index = Math.floor(((value - origin) / size) * count);
  return Math.min(count - 1, Math.max(0, index));
}

/** Throws unless ``bounds`` has finite corners with min below max. */
export function assertBounds(name: string, bounds: ViewportBounds): void {
  const { minX, minY, maxX, maxY } = bounds;
  if (![minX, minY, maxX, maxY].every(Number.isFinite) || minX >= maxX || minY >= maxY) {
    throw new RangeError(`${name} must have finite corners with min below max.`);
  }
}

function identityIds(nodeCount: number): Uint32Array {
  const ids = new Uint32Array(nodeCount);
  for (let index = 0; index < nodeCount; index += 1) ids[index] = index;
  return ids;
}

export function buildTilePyramid(
  input: TilePyramidInput,
  options: TilePyramidOptions = {},
): TilePyramid {
  const capacity = options.tileCapacity ?? 4096;
  const maxLevel = options.maxLevel ?? 14;
  const inlineEdges = options.inlineEdges ?? 8192;
  if (!Number.isInteger(inlineEdges) || inlineEdges < 0) {
    throw new RangeError("inlineEdges must be a non-negative integer.");
  }
  if (!Number.isInteger(capacity) || capacity < 1) {
    throw new RangeError("tileCapacity must be a positive integer.");
  }
  if (!Number.isInteger(maxLevel) || maxLevel < 0 || maxLevel > 24) {
    throw new RangeError("maxLevel must be an integer from 0 to 24.");
  }
  if (options.home) assertBounds("home", options.home);
  const graph: StaticGraph = { ...input, ids: input.ids ?? identityIds(input.nodeCount) };
  if (graph.ids.length !== graph.nodeCount) {
    throw new RangeError(`ids has ${graph.ids.length} values, expected ${graph.nodeCount}.`);
  }
  const n = graph.nodeCount;
  assertUniqueIds(graph.ids);
  const extent = boundsOfPositions(graph.positions, n) ?? { minX: 0, minY: 0, maxX: 1, maxY: 1 };
  const span = Math.max(extent.maxX - extent.minX, extent.maxY - extent.minY, 1e-6);
  // A hair larger than the extent so the far edge is inside the last tile.
  const size = span * (1 + 1e-6);
  const originX = (extent.minX + extent.maxX) / 2 - size / 2;
  const originY = (extent.minY + extent.maxY) / 2 - size / 2;

  // 1. Assign each node to a tile, most important first.
  const order = rankOrder(graph);
  const levelOf = new Uint8Array(n);
  const codeOf = new Float64Array(n);
  const fill: Array<Map<number, number>> = [];
  for (let level = 0; level <= maxLevel; level += 1) fill.push(new Map());
  for (let rank = 0; rank < n; rank += 1) {
    const node = order[rank];
    const x = graph.positions[node * 2];
    const y = graph.positions[node * 2 + 1];
    for (let level = 0; level <= maxLevel; level += 1) {
      const code = tileCode(level, tileIndex(x, originX, size, level), tileIndex(y, originY, size, level));
      const used = fill[level].get(code) ?? 0;
      if (used < capacity || level === maxLevel) {
        fill[level].set(code, used + 1);
        levelOf[node] = level;
        codeOf[node] = code;
        break;
      }
    }
  }

  // 2. Dense tile numbering and each node's slot in its tile, in rank order.
  const tileKeys: Array<{ level: number; code: number; count: number }> = [];
  const tileIdOf = fill.map(() => new Map<number, number>());
  for (let level = 0; level <= maxLevel; level += 1) {
    for (const code of [...fill[level].keys()].sort((a, b) => a - b)) {
      tileIdOf[level].set(code, tileKeys.length);
      tileKeys.push({ level, code, count: fill[level].get(code) ?? 0 });
    }
  }
  const tileOf = new Uint32Array(n);
  const localOf = new Uint32Array(n);
  const members: Uint32Array[] = tileKeys.map(({ count }) => new Uint32Array(count));
  const memberFill = new Uint32Array(tileKeys.length);
  for (let rank = 0; rank < n; rank += 1) {
    const node = order[rank];
    const tile = tileIdOf[levelOf[node]].get(codeOf[node]);
    if (tile === undefined) throw new Error("internal: node without a tile");
    tileOf[node] = tile;
    localOf[node] = memberFill[tile];
    members[tile][memberFill[tile]] = node;
    memberFill[tile] += 1;
  }

  // 3. Each edge goes to the tile of the endpoint that loads last.
  const loadsAfter = (a: number, b: number) =>
    levelOf[a] !== levelOf[b]
      ? levelOf[a] > levelOf[b]
      : graph.lodRank[a] !== graph.lodRank[b]
        ? graph.lodRank[a] > graph.lodRank[b]
        : a > b;
  // Self-loops draw nothing, so no tile stores them.
  const isLoop = (edge: number) => graph.edges[edge * 2] === graph.edges[edge * 2 + 1];
  const edgeCounts = new Uint32Array(tileKeys.length + 1);
  const ownerOfEdge = new Uint32Array(graph.edgeCount);
  for (let edge = 0; edge < graph.edgeCount; edge += 1) {
    if (isLoop(edge)) continue;
    const a = graph.edges[edge * 2];
    const b = graph.edges[edge * 2 + 1];
    const owner = loadsAfter(a, b) ? a : b;
    ownerOfEdge[edge] = owner;
    edgeCounts[tileOf[owner] + 1] += 1;
  }
  for (let tile = 0; tile < tileKeys.length; tile += 1) edgeCounts[tile + 1] += edgeCounts[tile];
  const cursor = edgeCounts.slice(0, tileKeys.length);
  const edgeSlots = new Uint32Array(graph.edgeCount);
  for (let edge = 0; edge < graph.edgeCount; edge += 1) {
    if (!isLoop(edge)) edgeSlots[cursor[tileOf[ownerOfEdge[edge]]]++] = edge;
  }

  // 4. Encode.
  const tiles: BuiltTile[] = [];
  const manifestTiles: number[][] = Array.from({ length: maxLevel + 1 }, () => []);
  const manifestEdgeFiles: number[][] = Array.from({ length: maxLevel + 1 }, () => []);
  for (let tile = 0; tile < tileKeys.length; tile += 1) {
    const { level, code } = tileKeys[tile];
    const nodes = members[tile];
    const count = nodes.length;
    const ids = new Uint32Array(count);
    const positions = new Float32Array(count * 2);
    const lodRank = new Uint32Array(count);
    const radii = graph.radii ? new Float32Array(count) : undefined;
    const colors = graph.colors ? new Uint8Array(count * 4) : undefined;
    const categories = graph.categories ? new Uint16Array(count) : undefined;
    const labels = graph.labelAt ? new Array<string | null>(count) : undefined;
    for (let local = 0; local < count; local += 1) {
      const node = nodes[local];
      ids[local] = graph.ids[node];
      positions[local * 2] = graph.positions[node * 2];
      positions[local * 2 + 1] = graph.positions[node * 2 + 1];
      lodRank[local] = graph.lodRank[node];
      if (radii && graph.radii) radii[local] = graph.radii[node];
      if (colors && graph.colors) colors.set(graph.colors.subarray(node * 4, node * 4 + 4), local * 4);
      if (categories && graph.categories) categories[local] = graph.categories[node];
      if (labels && graph.labelAt) labels[local] = graph.labelAt(node);
    }
    const slots = edgeSlots.subarray(edgeCounts[tile], edgeCounts[tile + 1]);
    const sorted = Array.from(slots).sort(
      (a, b) => localOf[ownerOfEdge[a]] - localOf[ownerOfEdge[b]] || a - b,
    );
    const edgeOwner = new Uint32Array(sorted.length);
    const edgeOther = new Uint32Array(sorted.length);
    sorted.forEach((edge, index) => {
      const owner = ownerOfEdge[edge];
      const a = graph.edges[edge * 2];
      const other = a === owner ? graph.edges[edge * 2 + 1] : a;
      edgeOwner[index] = localOf[owner];
      edgeOther[index] = graph.ids[other];
    });
    const inline = Math.min(inlineEdges, sorted.length);
    const edgeBytes =
      sorted.length > inline
        ? encodeTileEdges({
            edgeCount: sorted.length - inline,
            edgeOwner: edgeOwner.subarray(inline),
            edgeOther: edgeOther.subarray(inline),
          })
        : null;
    const bytes = encodeTile({
      nodeCount: count,
      ids,
      positions,
      lodRank,
      radii,
      colors,
      categories,
      labels,
      edgeCount: inline,
      edgeOwner: edgeOwner.subarray(0, inline),
      edgeOther: edgeOther.subarray(0, inline),
    });
    const { x, y } = tileXY(level, code);
    tiles.push({ level, x, y, bytes, edgeBytes });
    manifestTiles[level].push(code);
    if (edgeBytes) manifestEdgeFiles[level].push(code);
  }
  while (manifestTiles.length > 1 && manifestTiles[manifestTiles.length - 1].length === 0) {
    manifestTiles.pop();
    manifestEdgeFiles.pop();
  }
  return {
    manifest: {
      format: "gpu-graph-tiles",
      version: 1,
      nodeCount: n,
      edgeCount: graph.edgeCount,
      extent,
      ...(options.home ? { home: { ...options.home } } : {}),
      originX,
      originY,
      size,
      tileCapacity: capacity,
      inlineEdges,
      maxLevel: manifestTiles.length - 1,
      tiles: manifestTiles,
      edgeFiles: manifestEdgeFiles,
    },
    tiles,
  };
}

function assertUniqueIds(ids: Uint32Array): void {
  const sorted = Uint32Array.from(ids).sort();
  for (let index = 1; index < sorted.length; index += 1) {
    if (sorted[index] === sorted[index - 1]) {
      throw new RangeError(
        `Node id ${sorted[index]} appears twice. Tiles name edge endpoints by id, so ids must be unique.`,
      );
    }
  }
}
