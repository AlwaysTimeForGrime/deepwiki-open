import { describe, expect, it } from "vitest";
import type { GraphWindow } from "../../../../src/index.ts";
import { BUCKET_COLORS, UNEXPOSED_BUCKET } from "../../pipeline/exposure.ts";
import { EDGE_ALPHA, exposureEdgeStyle } from "../src/edges.ts";

function windowWith(categories: number[]): GraphWindow {
  return {
    nodeCount: categories.length,
    ids: Uint32Array.from(categories.map((_, index) => index)),
    positions: new Float32Array(categories.length * 2),
    categories: Uint16Array.from(categories),
    edgeCount: 0,
    edges: new Uint32Array(0),
    hasMore: false,
  };
}

describe("exposureEdgeStyle", () => {
  // Nodes: a seed, a 1-hop, a 3-hop and an unexposed package.
  const window = windowWith([0, 1, 3, UNEXPOSED_BUCKET]);

  it("draws an edge between two exposed packages first, in its farther end's color", () => {
    const [r, g, b] = BUCKET_COLORS[3];
    expect(exposureEdgeStyle(window, 0, 2)).toEqual({ tier: 0, color: [r, g, b, EDGE_ALPHA] });
    expect(exposureEdgeStyle(window, 2, 1)?.color.slice(0, 3)).toEqual([r, g, b]);
  });

  it("draws an edge that touches an unexposed package after, in the no-path color and just as bright", () => {
    const [r, g, b] = BUCKET_COLORS[UNEXPOSED_BUCKET];
    expect(exposureEdgeStyle(window, 1, 3)).toEqual({ tier: 1, color: [r, g, b, EDGE_ALPHA] });
    expect(exposureEdgeStyle(window, 3, 0)).toEqual({ tier: 1, color: [r, g, b, EDGE_ALPHA] });
  });

  it("leaves a window without categories to the default style", () => {
    const plain = { ...window, categories: undefined };
    expect(exposureEdgeStyle(plain, 0, 1)).toBeNull();
  });
});
