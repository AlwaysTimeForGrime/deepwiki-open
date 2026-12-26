/**
 * The ``.ggraph`` file: a laid-out graph as one little-endian binary blob.
 *
 * Built so a browser can go from bytes to GPU buffers without parsing: every
 * column is a typed-array view straight onto the file's ArrayBuffer, aligned to
 * four bytes. A million-node graph decodes in a few milliseconds because
 * decoding allocates nothing but the views.
 *
 * Layout:
 *
 *   magic "GGRF" | u32 version | u32 nodeCount | u32 edgeCount | u32 flags
 *   u32  ids[n]
 *   f32  positions[2n]        x, y
 *   u32  lodRank[n]           0 is the most important node
 *   f32  radii[n]             if flags & RADII
 *   u8   colors[4n]           if flags & COLORS, RGBA
 *   u16  categories[n]        if flags & CATEGORIES (padded to 4 bytes)
 *   u32  edges[2m]            source, target node indices
 *   u32  labelOffsets[n + 1]  if flags & LABELS, byte offsets into labelBytes
 *   u8   labelBytes[...]      UTF-8, an empty label means "no label"
 */

import type { StaticGraph } from "./streaming/source.ts";
import {
  assertLength,
  assertNodeColumns,
  columnReader,
  columnWriter,
  encodeLabels,
  FLAG_LABELS,
  labelColumnsBytes,
  nodeColumnsLayout,
  openFile,
  readLabels,
  readNodeColumns,
  writeHeader,
  writeLabels,
  writeNodeColumns,
} from "./binary.ts";

const MAGIC = 0x46524747; // "GGRF" read as a little-endian u32
export const GGRAPH_VERSION = 1;
const HEADER_BYTES = 20;
const NAME = ".ggraph";

export interface EncodableGraph extends Omit<StaticGraph, "labelAt"> {
  labels?: ReadonlyArray<string | null>;
}

export function encodeGraph(graph: EncodableGraph): Uint8Array {
  const n = graph.nodeCount;
  const m = graph.edgeCount;
  assertNodeColumns(graph, n);
  assertLength("edges", graph.edges.length, m * 2);
  if (graph.labels) assertLength("labels", graph.labels.length, n);
  const labels = graph.labels ? encodeLabels(graph.labels) : undefined;
  const nodes = nodeColumnsLayout(graph, n);
  const flags = nodes.flags | (labels ? FLAG_LABELS : 0);
  const size = HEADER_BYTES + nodes.bytes + m * 8 + (labels ? labelColumnsBytes(labels) : 0);

  const buffer = new ArrayBuffer(size);
  writeHeader(buffer, MAGIC, [GGRAPH_VERSION, n, m, flags]);
  // Each column is written straight into its typed view on the output, one
  // copy whether the input is a typed array or a plain one.
  const column = columnWriter(buffer, HEADER_BYTES);
  writeNodeColumns(column, graph, n);
  column(Uint32Array, m * 2).set(graph.edges);
  if (labels) writeLabels(column, labels);
  return new Uint8Array(buffer);
}

/** Decode a ``.ggraph`` buffer into views over it. Throws on a malformed or
 *  truncated file rather than returning a partial graph. */
export function decodeGraph(source: ArrayBuffer | Uint8Array): StaticGraph {
  const file = openFile(source, { name: NAME, magic: MAGIC, version: GGRAPH_VERSION, headerBytes: HEADER_BYTES });
  const [n, m, flags] = file.fields;
  const take = columnReader(file, HEADER_BYTES, NAME);
  const nodes = readNodeColumns(take, n, flags);
  const edges = take(Uint32Array, m * 2);
  for (let index = 0; index < edges.length; index += 1) {
    if (edges[index] >= n) {
      throw new RangeError(`.ggraph edge endpoint ${edges[index]} is outside ${n} nodes.`);
    }
  }
  const labelAt = flags & FLAG_LABELS ? readLabels(take, n, NAME) : undefined;
  return { nodeCount: n, ...nodes, labelAt, edgeCount: m, edges };
}
