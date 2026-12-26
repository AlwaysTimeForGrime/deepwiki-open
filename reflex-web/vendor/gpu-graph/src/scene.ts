/**
 * The GPU scene: everything the layers draw, as flat typed arrays.
 *
 * A scene is the hand-off between whatever decoded the data and deck.gl. Every
 * array is laid out the way the layers bind it as a vertex attribute, so a
 * layer update is a buffer upload and never a per-node JavaScript callback.
 * That is the difference between drawing a hundred thousand nodes and drawing
 * a million.
 */

import {
  colorToBuffer,
  DEFAULT_NODE_COLOR,
  DIM_EDGE_TINT_ALPHA,
  EDGE_TINT_ALPHA,
  EDGE_WIDTH_PX,
  GRAPH_PALETTE,
  NODE_RIM_COLOR,
  NODE_RIM_WIDTH_PX,
} from "./colors.ts";
import type { GraphWindow } from "./streaming/source.ts";

/** The arrays the node, edge, arrow and overlay layers read. */
export interface GpuGraphScene {
  nodeCount: number;
  /** x, y, z per node (z is always 0 for a 2D layout). */
  nodePositions: Float32Array;
  /** World-space radius per node. */
  nodeRadii: Float32Array;
  /** RGBA bytes per node. */
  nodeFillColors: Uint8ClampedArray;
  nodeLineColors: Uint8ClampedArray;
  nodeLineWidths: Float32Array;
  /** x, y, z of each edge's source and target. */
  edgeSourcePositions: Float32Array;
  edgeTargetPositions: Float32Array;
  edgeColors: Uint8ClampedArray;
  /** Edge width in pixels. Its length is the drawn edge count. */
  edgeWidths: Float32Array;
}

/** The arrays an edge layer draws from. */
export type SceneEdges = Pick<
  GpuGraphScene,
  "edgeSourcePositions" | "edgeTargetPositions" | "edgeColors" | "edgeWidths"
>;

/** Copies of the arrays of ``edges`` (indices into the scene's), in that
 *  order. */
export function gatherEdges(scene: SceneEdges, edges: Uint32Array): SceneEdges {
  const count = edges.length;
  const edgeSourcePositions = new Float32Array(count * 3);
  const edgeTargetPositions = new Float32Array(count * 3);
  const edgeColors = new Uint8ClampedArray(count * 4);
  const edgeWidths = new Float32Array(count);
  for (let index = 0; index < count; index += 1) {
    const edge = edges[index];
    for (let axis = 0; axis < 3; axis += 1) {
      edgeSourcePositions[index * 3 + axis] = scene.edgeSourcePositions[edge * 3 + axis];
      edgeTargetPositions[index * 3 + axis] = scene.edgeTargetPositions[edge * 3 + axis];
    }
    for (let channel = 0; channel < 4; channel += 1) {
      edgeColors[index * 4 + channel] = scene.edgeColors[edge * 4 + channel];
    }
    edgeWidths[index] = scene.edgeWidths[edge];
  }
  return { edgeSourcePositions, edgeTargetPositions, edgeColors, edgeWidths };
}

/** A scene built from a window, plus what an interaction layer needs. */
export interface WindowScene extends GpuGraphScene {
  /** The window's stable node ids, index-aligned with the scene. */
  nodeIds: Uint32Array;
  /** Connections per node within the window, for label priority. */
  nodeDegree: Uint32Array;
  /** Each edge's tier from ``edgeStyle``, 0 without one. Lower tiers are
   *  drawn first when the edges on screen are cut to a budget. */
  edgeTiers: Uint8Array;
}

/** How one edge of a window is drawn. */
export interface EdgeStyle {
  /** 0 to 255. Lower tiers are drawn first and are the last cut when the
   *  view has more edges than it can show. */
  tier: number;
  /** RGBA, 0 to 255 each. */
  color: readonly [number, number, number, number];
}

/** Style an edge between window nodes ``a`` and ``b`` (indices into the
 *  window). ``null`` keeps the default: tier 0, tinted with ``a``'s color. */
export type EdgeStyleFn = (window: GraphWindow, a: number, b: number) => EdgeStyle | null;

export interface BuildWindowSceneOptions {
  /** RGBA used for a node with no color and no category. */
  defaultNodeColor?: [number, number, number, number];
  /** Category index to RGBA. Defaults to the built-in categorical palette. */
  palette?: ReadonlyArray<[number, number, number, number]>;
  /** Tier and color per edge. Default: tier 0, the source node's tint. */
  edgeStyle?: EdgeStyleFn;
}

/** World radius for a node with no explicit radius, from its degree. Square
 *  root so area, not diameter, tracks connectivity. */
export function defaultNodeRadius(degree: number): number {
  return 1.5 + Math.sqrt(Math.max(0, degree)) * 0.9;
}

function windowDegrees(window: GraphWindow): Uint32Array {
  const degree = new Uint32Array(window.nodeCount);
  for (let edge = 0; edge < window.edgeCount; edge += 1) {
    const source = window.edges[edge * 2];
    const target = window.edges[edge * 2 + 1];
    if (source < window.nodeCount) degree[source] += 1;
    if (target < window.nodeCount) degree[target] += 1;
  }
  return degree;
}

function fillNodeColor(
  window: GraphWindow,
  index: number,
  out: Uint8ClampedArray,
  palette: ReadonlyArray<[number, number, number, number]>,
  fallback: [number, number, number, number],
): void {
  const offset = index * 4;
  if (window.colors) {
    out[offset] = window.colors[offset];
    out[offset + 1] = window.colors[offset + 1];
    out[offset + 2] = window.colors[offset + 2];
    out[offset + 3] = window.colors[offset + 3];
    return;
  }
  if (window.categories && palette.length > 0) {
    const color = palette[window.categories[index] % palette.length];
    colorToBuffer(out, offset, color);
    return;
  }
  colorToBuffer(out, offset, fallback);
}

/**
 * Lay a window out as GPU buffers.
 *
 * One pass over nodes and one over edges, no per-node objects. Edges inherit
 * their source node's hue at low alpha so cluster structure reads as colored
 * flows rather than a white blowout at every hub. Edges keep window order, so
 * a source that sorts them by importance lets a renderer draw a prefix.
 */
export function buildWindowScene(
  window: GraphWindow,
  options: BuildWindowSceneOptions = {},
): WindowScene {
  const count = window.nodeCount;
  const palette = options.palette ?? GRAPH_PALETTE;
  const fallback = options.defaultNodeColor ?? DEFAULT_NODE_COLOR;
  const degree = windowDegrees(window);

  const nodePositions = new Float32Array(count * 3);
  const nodeRadii = new Float32Array(count);
  const nodeFillColors = new Uint8ClampedArray(count * 4);
  const nodeLineColors = new Uint8ClampedArray(count * 4);
  const nodeLineWidths = new Float32Array(count);
  for (let index = 0; index < count; index += 1) {
    nodePositions[index * 3] = window.positions[index * 2];
    nodePositions[index * 3 + 1] = window.positions[index * 2 + 1];
    nodeRadii[index] = window.radii
      ? window.radii[index]
      : defaultNodeRadius(degree[index]);
    fillNodeColor(window, index, nodeFillColors, palette, fallback);
    colorToBuffer(nodeLineColors, index * 4, NODE_RIM_COLOR);
    nodeLineWidths[index] = NODE_RIM_WIDTH_PX;
  }

  const edgeSourcePositions = new Float32Array(window.edgeCount * 3);
  const edgeTargetPositions = new Float32Array(window.edgeCount * 3);
  const edgeColors = new Uint8ClampedArray(window.edgeCount * 4);
  const edgeWidths = new Float32Array(window.edgeCount);
  const edgeTiers = new Uint8Array(window.edgeCount);
  const edgeStyle = options.edgeStyle;
  let drawn = 0;
  for (let edge = 0; edge < window.edgeCount; edge += 1) {
    const source = window.edges[edge * 2];
    const target = window.edges[edge * 2 + 1];
    if (source >= count || target >= count) continue;
    edgeSourcePositions[drawn * 3] = nodePositions[source * 3];
    edgeSourcePositions[drawn * 3 + 1] = nodePositions[source * 3 + 1];
    edgeTargetPositions[drawn * 3] = nodePositions[target * 3];
    edgeTargetPositions[drawn * 3 + 1] = nodePositions[target * 3 + 1];
    const style = edgeStyle?.(window, source, target) ?? null;
    if (style) {
      colorToBuffer(edgeColors, drawn * 4, style.color);
      edgeTiers[drawn] = Math.min(255, Math.max(0, Math.round(style.tier)));
    } else {
      edgeColors[drawn * 4] = nodeFillColors[source * 4];
      edgeColors[drawn * 4 + 1] = nodeFillColors[source * 4 + 1];
      edgeColors[drawn * 4 + 2] = nodeFillColors[source * 4 + 2];
      edgeColors[drawn * 4 + 3] = EDGE_TINT_ALPHA;
    }
    edgeWidths[drawn] = EDGE_WIDTH_PX;
    drawn += 1;
  }

  return {
    nodeCount: count,
    nodeIds: window.ids,
    nodeDegree: degree,
    nodePositions,
    nodeRadii,
    nodeFillColors,
    nodeLineColors,
    nodeLineWidths,
    edgeSourcePositions: edgeSourcePositions.subarray(0, drawn * 3),
    edgeTargetPositions: edgeTargetPositions.subarray(0, drawn * 3),
    edgeColors: edgeColors.subarray(0, drawn * 4),
    edgeWidths: edgeWidths.subarray(0, drawn),
    edgeTiers: edgeTiers.subarray(0, drawn),
  };
}

/** Alpha left on a node or edge outside the spotlight keep-set. Kept high
 *  enough that the glow pass still reads the dimmed mass as ambience rather
 *  than blacking out the whole canvas around the selection. */
const DIM_NODE_FILL_ALPHA = 80;
const DIM_NODE_RIM_ALPHA = 120;

/**
 * A copy of ``scene`` with everything outside ``keepIds`` (stable node ids)
 * faded to a whisper. Positions, radii and ordering are shared; only the
 * color buffers are cloned, so both the ink and glow paths dim alike.
 * Edges stay lit only when BOTH endpoints are kept — an edge to a dimmed
 * node is dimmed with it.
 */
export function dimWindowScene(
  scene: WindowScene,
  window: GraphWindow,
  keepIds: ReadonlySet<number>,
): WindowScene {
  const count = scene.nodeCount;
  const keep = new Uint8Array(count);
  for (let index = 0; index < count; index += 1) {
    keep[index] = keepIds.has(scene.nodeIds[index]) ? 1 : 0;
  }

  const nodeFillColors = new Uint8ClampedArray(scene.nodeFillColors);
  const nodeLineColors = new Uint8ClampedArray(scene.nodeLineColors);
  for (let index = 0; index < count; index += 1) {
    if (keep[index]) continue;
    const fill = index * 4;
    nodeFillColors[fill + 3] = Math.min(
      nodeFillColors[fill + 3],
      DIM_NODE_FILL_ALPHA,
    );
    nodeLineColors[fill + 3] = Math.min(
      nodeLineColors[fill + 3],
      DIM_NODE_RIM_ALPHA,
    );
  }

  // Scene edges follow window.edges order minus out-of-range endpoints,
  // the same compaction buildWindowScene applied.
  const edgeColors = new Uint8ClampedArray(scene.edgeColors);
  let drawn = 0;
  for (let pair = 0; pair + 1 < window.edges.length; pair += 2) {
    const source = window.edges[pair];
    const target = window.edges[pair + 1];
    if (source >= count || target >= count) continue;
    if (!(keep[source] && keep[target])) {
      edgeColors[drawn * 4 + 3] = Math.min(
        edgeColors[drawn * 4 + 3],
        DIM_EDGE_TINT_ALPHA * 3,
      );
    }
    drawn += 1;
  }

  return { ...scene, nodeFillColors, nodeLineColors, edgeColors };
}
