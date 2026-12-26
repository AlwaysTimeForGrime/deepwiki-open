/**
 * The ``.ggtile`` file: one tile of a static tile pyramid.
 *
 * A pyramid splits a laid-out graph into square tiles, level by level, so a
 * browser can stream it from plain files on a CDN with no server. Each node
 * lives in exactly one tile: the coarsest tile, in rank order, that still had
 * room for it. Zoomed out you load a few coarse tiles holding the most
 * important nodes. Zoomed in you add finer tiles that hold the rest.
 *
 * Each edge is stored once, in the tile of the endpoint that loads LAST (the
 * deeper one, or the lower-ranked one at the same depth). The other endpoint
 * is named by its id, so it resolves against whatever is already loaded.
 *
 * Layout, little-endian, every column 4-byte aligned:
 *
 *   magic "GGTL" | u32 version | u32 nodeCount | u32 edgeCount | u32 flags
 *   u32  ids[n]
 *   f32  positions[2n]
 *   u32  lodRank[n]
 *   f32  radii[n]              if flags & RADII
 *   u8   colors[4n]            if flags & COLORS
 *   u16  categories[n]         if flags & CATEGORIES (padded to 4 bytes)
 *   u32  edgeOwner[m]          tile-local index of the endpoint stored here
 *   u32  edgeOther[m]          id of the other endpoint
 *   u32  labelOffsets[n + 1]   if flags & LABELS
 *   u8   labelBytes[...]
 *
 * Nodes are in ascending lodRank, and edges in ascending owner index.
 *
 * A tile keeps at most the pyramid's ``inlineEdges`` edges, those of its most
 * important nodes. The rest go to ``level/x/y.edges.ggtile`` (magic "GGTE":
 * u32 version, u32 edgeCount, u32 edgeOwner[m], u32 edgeOther[m]), which a
 * viewer loads only once it has zoomed well inside the tile. Without the split
 * the coarse tiles, whose nodes are the hubs, would carry most of the graph's
 * edges into the very first view.
 */

import {
  assertLength,
  assertNodeColumns,
  columnReader,
  columnWriter,
  encodeLabels,
  FLAG_CATEGORIES,
  FLAG_COLORS,
  FLAG_LABELS,
  FLAG_RADII,
  labelColumnsBytes,
  nodeColumnsLayout,
  openFile,
  readLabels,
  readNodeColumns,
  writeHeader,
  writeLabels,
  writeNodeColumns,
} from "../binary.ts";

const MAGIC = 0x4c544747; // "GGTL" read as a little-endian u32
export const GGTILE_VERSION = 1;

export const TILE_FLAG_RADII = FLAG_RADII;
export const TILE_FLAG_COLORS = FLAG_COLORS;
export const TILE_FLAG_CATEGORIES = FLAG_CATEGORIES;
export const TILE_FLAG_LABELS = FLAG_LABELS;
const HEADER_BYTES = 20;
const NAME = ".ggtile";

export interface GraphTile {
  nodeCount: number;
  ids: Uint32Array;
  positions: Float32Array;
  lodRank: Uint32Array;
  radii?: Float32Array;
  colors?: Uint8Array | Uint8ClampedArray;
  categories?: Uint16Array;
  labelAt?: (index: number) => string | null;
  edgeCount: number;
  edgeOwner: Uint32Array;
  edgeOther: Uint32Array;
}

export interface EncodableTile extends Omit<GraphTile, "labelAt"> {
  labels?: ReadonlyArray<string | null>;
}

export function encodeTile(tile: EncodableTile): Uint8Array {
  const n = tile.nodeCount;
  const m = tile.edgeCount;
  assertNodeColumns(tile, n);
  assertLength("edgeOwner", tile.edgeOwner.length, m);
  assertLength("edgeOther", tile.edgeOther.length, m);
  if (tile.labels) assertLength("labels", tile.labels.length, n);
  const labels = tile.labels ? encodeLabels(tile.labels) : undefined;
  const nodes = nodeColumnsLayout(tile, n);
  const flags = nodes.flags | (labels ? FLAG_LABELS : 0);
  const size = HEADER_BYTES + nodes.bytes + m * 8 + (labels ? labelColumnsBytes(labels) : 0);

  const buffer = new ArrayBuffer(size);
  writeHeader(buffer, MAGIC, [GGTILE_VERSION, n, m, flags]);
  const column = columnWriter(buffer, HEADER_BYTES);
  writeNodeColumns(column, tile, n);
  column(Uint32Array, m).set(tile.edgeOwner);
  column(Uint32Array, m).set(tile.edgeOther);
  if (labels) writeLabels(column, labels);
  return new Uint8Array(buffer);
}

/** Throws unless every owner is a node of the tile and owners never
 *  decrease, which is what lets a reader find a node's edges as one range. */
function assertOwners(edgeOwner: Uint32Array, nodeCount: number, name: string): void {
  for (let edge = 0; edge < edgeOwner.length; edge += 1) {
    if (edgeOwner[edge] >= nodeCount) {
      throw new RangeError(`${name} edge owner ${edgeOwner[edge]} is outside ${nodeCount} nodes.`);
    }
    if (edge > 0 && edgeOwner[edge] < edgeOwner[edge - 1]) {
      throw new RangeError(`${name} edge owners decrease at edge ${edge}.`);
    }
  }
}

/** Decode a ``.ggtile`` buffer into views over it. Throws on a malformed or
 *  truncated tile rather than returning part of one. */
export function decodeTile(source: ArrayBuffer | Uint8Array): GraphTile {
  const file = openFile(source, { name: NAME, magic: MAGIC, version: GGTILE_VERSION, headerBytes: HEADER_BYTES });
  const [n, m, flags] = file.fields;
  const take = columnReader(file, HEADER_BYTES, NAME);
  const nodes = readNodeColumns(take, n, flags);
  const edgeOwner = take(Uint32Array, m);
  const edgeOther = take(Uint32Array, m);
  assertOwners(edgeOwner, n, NAME);
  const labelAt = flags & FLAG_LABELS ? readLabels(take, n, NAME) : undefined;
  return { nodeCount: n, ...nodes, labelAt, edgeCount: m, edgeOwner, edgeOther };
}

const EDGE_MAGIC = 0x45544747; // "GGTE"
const EDGE_HEADER_BYTES = 12;
const EDGE_NAME = "tile edge";

export interface TileEdges {
  edgeCount: number;
  edgeOwner: Uint32Array;
  edgeOther: Uint32Array;
}

export function encodeTileEdges(edges: TileEdges): Uint8Array {
  const m = edges.edgeCount;
  assertLength("edgeOwner", edges.edgeOwner.length, m);
  assertLength("edgeOther", edges.edgeOther.length, m);
  const buffer = new ArrayBuffer(EDGE_HEADER_BYTES + m * 8);
  writeHeader(buffer, EDGE_MAGIC, [GGTILE_VERSION, m]);
  const column = columnWriter(buffer, EDGE_HEADER_BYTES);
  column(Uint32Array, m).set(edges.edgeOwner);
  column(Uint32Array, m).set(edges.edgeOther);
  return new Uint8Array(buffer);
}

/** Decode a tile's overflow edges. ``nodeCount`` is the tile's, to check
 *  every owner against. */
export function decodeTileEdges(source: ArrayBuffer | Uint8Array, nodeCount: number): TileEdges {
  const file = openFile(source, {
    name: EDGE_NAME,
    magic: EDGE_MAGIC,
    version: GGTILE_VERSION,
    headerBytes: EDGE_HEADER_BYTES,
  });
  const [m] = file.fields;
  const take = columnReader(file, EDGE_HEADER_BYTES, "Tile edge");
  const edgeOwner = take(Uint32Array, m);
  const edgeOther = take(Uint32Array, m);
  assertOwners(edgeOwner, nodeCount, "Tile edge file");
  return { edgeCount: m, edgeOwner, edgeOther };
}

/** A tile with its overflow edges appended. The builder sorts a tile's edges
 *  by owner and then splits them, so every overflow owner is at or after
 *  every inline owner and the result is still in ascending owner order. */
export function withTileEdges(tile: GraphTile, more: TileEdges): GraphTile {
  const lastInline = tile.edgeCount > 0 ? tile.edgeOwner[tile.edgeCount - 1] : 0;
  if (more.edgeCount > 0 && more.edgeOwner[0] < lastInline) {
    throw new RangeError("Tile edge file owners start before the tile's own edges end.");
  }
  const edgeCount = tile.edgeCount + more.edgeCount;
  const edgeOwner = new Uint32Array(edgeCount);
  const edgeOther = new Uint32Array(edgeCount);
  edgeOwner.set(tile.edgeOwner);
  edgeOwner.set(more.edgeOwner, tile.edgeCount);
  edgeOther.set(tile.edgeOther);
  edgeOther.set(more.edgeOther, tile.edgeCount);
  return { ...tile, edgeCount, edgeOwner, edgeOther };
}
