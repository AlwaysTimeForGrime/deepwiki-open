/**
 * Glow: how a scene's edges are dealt into exposures, when a glow picture
 * counts as finished, and which pass each layer is drawn in. The shaders
 * themselves need a GPU and are checked in a browser.
 */

import { describe, expect, it } from "vitest";
import { edgeExposure, EXPOSURE_EDGES, exposureCount, Glow, GLOW_LAYER_ID, glowLayerFilter, leastEdgeFade } from "../src/glow.ts";
import type { GpuGraphScene } from "../src/scene.ts";

/** A scene of one node and ``count`` edges, edge ``i`` marked with ``i``. */
function sceneWithEdges(count: number): GpuGraphScene {
  const marks = (size: number) => Float32Array.from({ length: count * size }, (_, at) => Math.floor(at / size));
  return {
    nodeCount: 1,
    nodePositions: new Float32Array(3),
    nodeRadii: new Float32Array([4]),
    nodeFillColors: new Uint8ClampedArray([255, 0, 0, 255]),
    edgeSourcePositions: marks(3),
    edgeTargetPositions: marks(3),
    edgeColors: new Uint8ClampedArray(count * 4).fill(96),
    edgeWidths: marks(1),
  } as unknown as GpuGraphScene;
}

describe("edgeExposure", () => {
  it("puts every edge in exactly one exposure, with its own position and color", () => {
    const scene = sceneWithEdges(10);

    const exposures = [0, 1, 2].map((index) => edgeExposure(scene, index, 3));

    expect(exposures.map(({ edgeWidths }) => edgeWidths.length)).toEqual([4, 3, 3]);
    expect(exposures.flatMap(({ edgeWidths }) => [...edgeWidths]).sort((a, b) => a - b)).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9]);
    expect([...exposures[1].edgeSourcePositions]).toEqual([1, 1, 1, 4, 4, 4, 7, 7, 7]);
    expect([...exposures[1].edgeColors]).toEqual(Array(12).fill(96));
  });

  it("gives a scene without edges one empty exposure, so its nodes are still drawn", () => {
    const scene = sceneWithEdges(0);

    expect(exposureCount(scene)).toBe(1);
    expect(edgeExposure(scene, 0, 1).edgeWidths.length).toBe(0);
  });

  it("never puts more than EXPOSURE_EDGES edges in one exposure", () => {
    const scene = sceneWithEdges(EXPOSURE_EDGES + 1);

    expect(exposureCount(scene)).toBe(2);
    expect(edgeExposure(scene, 0, 2).edgeWidths.length).toBeLessThanOrEqual(EXPOSURE_EDGES);
  });
});

describe("leastEdgeFade", () => {
  const view = { minX: 0, minY: 0, maxX: 100, maxY: 100 };

  /** ``count`` edges, one pixel wide, from far left of the view to far right
   *  at height ``y``. */
  function crossingEdges(count: number, y = 50): GpuGraphScene {
    const ends = (x: number) => Float32Array.from({ length: count * 3 }, (_, at) => [x, y, 0][at % 3]);
    return {
      ...sceneWithEdges(count),
      edgeSourcePositions: ends(-100_000),
      edgeTargetPositions: ends(100_000),
      edgeWidths: new Float32Array(count).fill(1),
    };
  }

  it("keeps long edges plain to see while few of them cross the view", () => {
    const clear = leastEdgeFade(crossingEdges(1), view, 1);

    expect(clear).toBeGreaterThan(0.2);
    expect(leastEdgeFade(crossingEdges(5), view, 1)).toBe(clear);
    expect(leastEdgeFade(crossingEdges(0), view, 1)).toBe(clear);
  });

  it("leaves them less light the more they cover each other, also when it samples them", () => {
    const some = leastEdgeFade(crossingEdges(1_000), view, 1);

    expect(some).toBeLessThan(0.01);
    expect(leastEdgeFade(crossingEdges(100_000), view, 1)).toBeCloseTo(some / 100, 8);
  });

  it("counts only the part of an edge in view, in pixels", () => {
    const clear = leastEdgeFade(crossingEdges(0), view, 1);

    expect(leastEdgeFade(crossingEdges(1_000, 500), view, 1)).toBe(clear);
    expect(leastEdgeFade(crossingEdges(100), view, 10)).toBe(clear);
    expect(leastEdgeFade(crossingEdges(100), view, 1)).toBeLessThan(clear);
  });
});

describe("Glow", () => {
  it("has nothing to develop before the first scene, so an idle graph asks for no frames", () => {
    const glow = new Glow();

    expect(glow.effect.isDeveloping).toBe(false);
    expect(glow.hasMoreLayers).toBe(false);
  });

  it("adds one edge exposure per call and stops when the scene has them all", () => {
    const glow = new Glow();
    const scene = sceneWithEdges(EXPOSURE_EDGES + 1);

    const first = glow.layers(scene);
    const moreAfterFirst = glow.hasMoreLayers;
    const second = glow.layers(scene);
    const third = glow.layers(scene);

    expect(moreAfterFirst).toBe(true);
    expect(glow.hasMoreLayers).toBe(false);
    expect([first.length, second.length, third.length]).toEqual([3, 4, 4]);
    expect(glow.effect.isDeveloping).toBe(true);
  });

  it("starts over for a new scene", () => {
    const glow = new Glow();
    const scene = sceneWithEdges(EXPOSURE_EDGES + 1);
    glow.layers(scene);
    glow.layers(scene);

    const layers = glow.layers(sceneWithEdges(5));

    expect(layers).toHaveLength(3);
    expect(glow.hasMoreLayers).toBe(false);
  });
});

describe("glowLayerFilter", () => {
  const layers = new Glow().layers(sceneWithEdges(1));
  const drawnIn = (renderPass: string, isPicking = false) =>
    layers.filter((layer) => glowLayerFilter({ layer, isPicking, renderPass })).map(({ id }) => id);

  it("draws only the tone map to the screen", () => {
    expect(drawnIn("screen")).toEqual([GLOW_LAYER_ID]);
  });

  it("keeps nodes pickable", () => {
    expect(drawnIn("picking", true)).toHaveLength(layers.length);
  });
});
