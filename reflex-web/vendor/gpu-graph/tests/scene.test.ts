import { describe, expect, it } from "vitest";
import { EDGE_TINT_ALPHA, GRAPH_PALETTE } from "../src/colors.ts";
import { buildWindowScene, defaultNodeRadius, dimWindowScene } from "../src/scene.ts";
import type { GraphWindow } from "../src/streaming/source.ts";

function triangle(): GraphWindow {
  return {
    nodeCount: 3,
    ids: Uint32Array.from([7, 8, 9]),
    positions: Float32Array.from([0, 0, 10, 0, 0, 10]),
    categories: Uint16Array.from([0, 1, 2]),
    edgeCount: 3,
    edges: Uint32Array.from([0, 1, 1, 2, 2, 0]),
    hasMore: false,
  };
}

describe("buildWindowScene", () => {
  it("lays positions out as xyz and derives radii from degree", () => {
    const scene = buildWindowScene(triangle());
    expect([...scene.nodePositions]).toEqual([0, 0, 0, 10, 0, 0, 0, 10, 0]);
    expect([...scene.nodeDegree]).toEqual([2, 2, 2]);
    expect(scene.nodeRadii[0]).toBeCloseTo(defaultNodeRadius(2));
  });

  it("colors by category and tints edges by their source", () => {
    const scene = buildWindowScene(triangle());
    expect([...scene.nodeFillColors.subarray(4, 8)]).toEqual(GRAPH_PALETTE[1]);
    expect([...scene.edgeColors.subarray(0, 4)]).toEqual([
      ...GRAPH_PALETTE[0].slice(0, 3),
      EDGE_TINT_ALPHA,
    ]);
    expect([...scene.edgeSourcePositions.subarray(3, 6)]).toEqual([10, 0, 0]);
  });

  it("takes each edge's tier and color from edgeStyle, and the default without one", () => {
    const scene = buildWindowScene(triangle(), {
      edgeStyle: (window, a, b) =>
        window.categories?.[a] === 2 || window.categories?.[b] === 2
          ? { tier: 3, color: [9, 8, 7, 6] }
          : null,
    });
    expect([...scene.edgeTiers]).toEqual([0, 3, 3]);
    expect([...scene.edgeColors.subarray(4, 8)]).toEqual([9, 8, 7, 6]);
    expect([...scene.edgeColors.subarray(0, 4)]).toEqual([
      ...GRAPH_PALETTE[0].slice(0, 3),
      EDGE_TINT_ALPHA,
    ]);
  });

  it("keeps explicit colors and radii over the defaults", () => {
    const window = triangle();
    window.colors = Uint8Array.from([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]);
    window.radii = Float32Array.from([4, 5, 6]);
    const scene = buildWindowScene(window);
    expect([...scene.nodeFillColors.subarray(8, 12)]).toEqual([9, 10, 11, 12]);
    expect([...scene.nodeRadii]).toEqual([4, 5, 6]);
  });

  it("skips edges whose endpoints are outside the window", () => {
    const window = triangle();
    window.edges = Uint32Array.from([0, 1, 1, 5, 2, 0]);
    const scene = buildWindowScene(window);
    expect(scene.edgeWidths.length).toBe(2);
  });
});

describe("dimWindowScene", () => {
  it("dims nodes and edges outside the keep-set, keeps the rest lit", () => {
    const window = triangle();
    const scene = buildWindowScene(window);
    // Keep node id 8 only: nodes 0 (id 7) and 2 (id 9) dim.
    const dimmed = dimWindowScene(scene, window, new Set([8]));
    expect(dimmed.nodeFillColors[3]).toBeLessThan(scene.nodeFillColors[3]);
    expect(dimmed.nodeFillColors[7]).toBe(scene.nodeFillColors[7]);
    expect(dimmed.nodeFillColors[11]).toBeLessThan(scene.nodeFillColors[11]);
    // Every edge touches a dimmed node here, so all edges dim.
    for (let e = 0; e < 3; e++) {
      expect(dimmed.edgeColors[e * 4 + 3]).toBeLessThan(
        scene.edgeColors[e * 4 + 3],
      );
    }
    // Positions and ordering are shared, not copied.
    expect(dimmed.nodePositions).toBe(scene.nodePositions);
    expect(dimmed.nodeIds).toBe(scene.nodeIds);
  });

  it("keeps an edge lit only when both endpoints are kept", () => {
    const window = triangle();
    const scene = buildWindowScene(window);
    // Keep ids 7 and 8: edge 0-1 lit; edges 1-2 and 2-0 dimmed.
    const dimmed = dimWindowScene(scene, window, new Set([7, 8]));
    expect(dimmed.edgeColors[3]).toBe(scene.edgeColors[3]);
    expect(dimmed.edgeColors[7]).toBeLessThan(scene.edgeColors[7]);
    expect(dimmed.edgeColors[11]).toBeLessThan(scene.edgeColors[11]);
  });
});
