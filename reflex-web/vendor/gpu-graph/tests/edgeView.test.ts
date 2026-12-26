import { describe, expect, it } from "vitest";
import { EDGE_TINT_ALPHA } from "../src/colors.ts";
import { clippedLength, LONG_EDGE_PX, selectViewEdges } from "../src/edgeView.ts";
import { buildWindowScene, type EdgeStyleFn } from "../src/scene.ts";
import type { GraphWindow } from "../src/streaming/source.ts";

const VIEW = { minX: 0, minY: 0, maxX: 100, maxY: 100 };

/** A window of the given node positions and edges. */
function windowOf(points: Array<[number, number]>, edges: Array<[number, number]>): GraphWindow {
  return {
    nodeCount: points.length,
    ids: Uint32Array.from(points.map((_, index) => index)),
    positions: Float32Array.from(points.flat()),
    edgeCount: edges.length,
    edges: Uint32Array.from(edges.flat()),
    hasMore: false,
  };
}

/** Each drawn edge as "a-b" by node index, in draw order. */
function drawnPairs(points: Array<[number, number]>, scene: ReturnType<typeof selectViewEdges>["scene"]): string[] {
  const indexOf = (x: number, y: number) => points.findIndex(([px, py]) => px === x && py === y);
  const pairs: string[] = [];
  for (let edge = 0; edge < scene.edgeWidths.length; edge += 1) {
    const s = scene.edgeSourcePositions;
    const t = scene.edgeTargetPositions;
    pairs.push(`${indexOf(s[edge * 3], s[edge * 3 + 1])}-${indexOf(t[edge * 3], t[edge * 3 + 1])}`);
  }
  return pairs;
}

describe("clippedLength", () => {
  it("measures the part of a segment inside the box", () => {
    expect(clippedLength(10, 10, 40, 50, VIEW)).toBeCloseTo(50);
    expect(clippedLength(-50, 50, 150, 50, VIEW)).toBeCloseTo(100);
    expect(clippedLength(50, 50, 50, 300, VIEW)).toBeCloseTo(50);
    expect(clippedLength(-10, -10, 110, 110, VIEW)).toBeCloseTo(Math.SQRT2 * 100);
  });

  it("is zero for a segment that misses the box", () => {
    expect(clippedLength(-10, 0, -10, 100, VIEW)).toBe(0);
    expect(clippedLength(150, -50, 250, 50, VIEW)).toBe(0);
    expect(clippedLength(-50, 120, 120, -50 + 300, VIEW)).toBe(0);
  });
});

describe("selectViewEdges", () => {
  const unlimited = { view: VIEW, pixelsPerUnit: 1, ink: null, limit: Infinity };

  it("keeps edges with an end in or near the view and drops lines that only pass through", () => {
    const points: Array<[number, number]> = [
      [50, 50], // 0 in view
      [60, 60], // 1 in view
      [110, 50], // 2 just off screen, inside the margin
      [400, 50], // 3 far right
      [-300, 50], // 4 far left
    ];
    const scene = buildWindowScene(windowOf(points, [[0, 1], [2, 3], [4, 3], [0, 3]]));
    const { scene: drawn } = selectViewEdges(scene, unlimited);
    // 4-3 crosses the view between two far nodes: not drawn.
    expect(drawnPairs(points, drawn).sort()).toEqual(["0-1", "0-3", "2-3"]);
  });

  it("draws lower tiers first, then shorter lines first within a tier", () => {
    const points: Array<[number, number]> = [
      [10, 10],
      [12, 10], // short
      [90, 90], // long
      [10, 90],
    ];
    const tierOf: EdgeStyleFn = (_window, a, b) => ({
      tier: a === 0 && b === 3 ? 1 : 0,
      color: [255, 255, 255, 255],
    });
    const window = windowOf(points, [[0, 3], [0, 2], [0, 1]]);
    const scene = buildWindowScene(window, { edgeStyle: tierOf });
    const { scene: drawn } = selectViewEdges(scene, unlimited);
    expect(drawnPairs(points, drawn)).toEqual(["0-1", "0-2", "0-3"]);
  });

  it("stops once the lines would cover the ink share, dimming a little first", () => {
    // Ten parallel lines 100 px long, 1.35 px wide: 135 px of ink each.
    const points: Array<[number, number]> = [];
    const edges: Array<[number, number]> = [];
    for (let line = 0; line < 10; line += 1) {
      points.push([0, line * 10 + 5], [100, line * 10 + 5]);
      edges.push([line * 2, line * 2 + 1]);
    }
    const scene = buildWindowScene(windowOf(points, edges));
    const perLine = 100 * scene.edgeWidths[0];
    const canvas = 100 * 100;

    // Room for exactly four lines, with no dimming allowed.
    const four = selectViewEdges(scene, { ...unlimited, ink: (4 * perLine) / canvas, minOpacity: 1 });
    expect(four.scene.edgeWidths.length).toBe(4);
    expect(four.opacity).toBe(1);

    // Room for four, dimmed to half: eight are drawn at half opacity.
    const dimmed = selectViewEdges(scene, { ...unlimited, ink: (4 * perLine) / canvas, minOpacity: 0.5 });
    expect(dimmed.scene.edgeWidths.length).toBe(8);
    expect(dimmed.opacity).toBeCloseTo(0.5);

    // The edge limit still caps the count.
    expect(selectViewEdges(scene, { ...unlimited, limit: 3 }).scene.edgeWidths.length).toBe(3);
  });

  it("fades long lines and leaves short ones as they are", () => {
    const points: Array<[number, number]> = [
      [50, 50],
      [60, 50],
      [50 + LONG_EDGE_PX * 4, 50],
    ];
    const scene = buildWindowScene(windowOf(points, [[0, 1], [0, 2]]));
    const { scene: drawn } = selectViewEdges(scene, unlimited);
    expect(drawnPairs(points, drawn)).toEqual(["0-1", "0-2"]);
    expect(drawn.edgeColors[3]).toBe(EDGE_TINT_ALPHA);
    expect(drawn.edgeColors[7]).toBe(Math.round(EDGE_TINT_ALPHA / 4));
  });

  it("leaves long lines unfaded when the view has ink to spare, and fades them when it is crowded", () => {
    // A close zoom: two lines from a node in view to nodes far off screen.
    const points: Array<[number, number]> = [
      [50, 50],
      [50 + LONG_EDGE_PX * 4, 50],
      [50, 50 + LONG_EDGE_PX * 4],
    ];
    const scene = buildWindowScene(windowOf(points, [[0, 1], [0, 2]]));
    const sparse = selectViewEdges(scene, { ...unlimited, ink: 0.22 });
    expect([sparse.scene.edgeColors[3], sparse.scene.edgeColors[7]]).toEqual([EDGE_TINT_ALPHA, EDGE_TINT_ALPHA]);

    // The same lines with room for a fifth of their ink fade in full.
    const visibleInk = 2 * 50 * scene.edgeWidths[0];
    const crowded = selectViewEdges(scene, { ...unlimited, ink: visibleInk / 5 / (100 * 100) });
    expect(crowded.scene.edgeColors[3]).toBe(Math.round(EDGE_TINT_ALPHA / 4));
  });

  it("keeps the input scene's node arrays", () => {
    const scene = buildWindowScene(windowOf([[1, 1], [2, 2]], [[0, 1]]));
    const { scene: drawn } = selectViewEdges(scene, unlimited);
    expect(drawn.nodePositions).toBe(scene.nodePositions);
    expect(drawn.nodeFillColors).toBe(scene.nodeFillColors);
  });
});
