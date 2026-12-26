/**
 * Camera ownership in GpuGraph: one pending fit, set by fit() and
 * fitBounds(), cleared by setView(), applied once at a real canvas size.
 *
 * WebGL and deck.gl are stubbed out: what is under test is which view the
 * renderer asks for, not how it is drawn.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../src/webgl.ts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../src/webgl.ts")>()),
  isWebglAvailable: () => true,
}));
vi.mock("../src/deck.ts", () => ({
  createGraphDeck: () => ({
    setProps: () => {},
    finalize: () => {},
    redraw: () => {},
    pickObject: () => null,
  }),
}));

import type { ViewportBounds } from "../src/bounds.ts";
import { GpuGraph } from "../src/renderer.ts";
import type { GraphWindowSource } from "../src/streaming/source.ts";
import { fitViewState } from "../src/viewport.ts";

const EXTENT: ViewportBounds = { minX: -500, minY: -500, maxX: 500, maxY: 500 };
const REAL = { width: 1200, height: 800 };

let resizeCallbacks: Array<() => void> = [];

beforeEach(() => {
  resizeCallbacks = [];
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resizeCallbacks.push(callback);
      }
      observe() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/** A container whose size the test sets, and a source whose extent the test
 *  releases, so each step of the race can be ordered by hand. */
function harness(initial: { width: number; height: number }) {
  const rect = { ...initial };
  const container = {
    addEventListener: () => {},
    removeEventListener: () => {},
    getBoundingClientRect: () => ({ ...rect, left: 0, top: 0 }),
  } as unknown as HTMLDivElement;
  let releaseExtent: (extent: ViewportBounds | null) => void = () => {};
  const extentPromise = new Promise<ViewportBounds | null>((resolve) => {
    releaseExtent = resolve;
  });
  const source: GraphWindowSource = {
    extent: () => extentPromise,
    fetchWindow: async () => ({
      nodeCount: 0,
      ids: new Uint32Array(0),
      positions: new Float32Array(0),
      edgeCount: 0,
      edges: new Uint32Array(0),
      hasMore: false,
    }),
  };
  const graph = new GpuGraph({ container, source, onError: () => {} });
  return {
    graph,
    resize: (size: { width: number; height: number }) => {
      Object.assign(rect, size);
      for (const callback of resizeCallbacks) callback();
    },
    arrive: async (extent: ViewportBounds | null = EXTENT) => {
      releaseExtent(extent);
      // Let the renderer's extent handler run.
      await extentPromise;
      await Promise.resolve();
    },
  };
}

function expectView(actual: { x: number; y: number; zoom: number }, expected: { x: number; y: number; zoom: number }) {
  expect(actual.x).toBeCloseTo(expected.x, 6);
  expect(actual.y).toBeCloseTo(expected.y, 6);
  expect(actual.zoom).toBeCloseTo(expected.zoom, 6);
}

describe("GpuGraph camera", () => {
  it("fits the extent when it arrives and nothing placed the camera", async () => {
    const { graph, arrive } = harness(REAL);
    await arrive();
    const fitted = fitViewState(EXTENT, REAL);
    expectView(graph.getView(), { x: fitted.target[0], y: fitted.target[1], zoom: fitted.zoom });
    graph.destroy();
  });

  it("keeps a setView made before the extent arrives", async () => {
    const { graph, arrive } = harness(REAL);
    graph.setView({ x: 42, y: -7, zoom: 3 });
    await arrive();
    expectView(graph.getView(), { x: 42, y: -7, zoom: 3 });
    graph.destroy();
  });

  it("keeps a setView made after a fit on an unmeasured canvas, once the canvas grows", async () => {
    const { graph, arrive, resize } = harness({ width: 0, height: 0 });
    await arrive();
    graph.setView({ x: 42, y: -7, zoom: 3 });
    resize(REAL);
    expectView(graph.getView(), { x: 42, y: -7, zoom: 3 });
    graph.destroy();
  });

  it("applies a fit made on an unmeasured canvas once it grows, and only then", async () => {
    const { graph, arrive, resize } = harness({ width: 0, height: 0 });
    await arrive();
    resize(REAL);
    const fitted = fitViewState(EXTENT, REAL);
    expectView(graph.getView(), { x: fitted.target[0], y: fitted.target[1], zoom: fitted.zoom });
    // An ordinary resize after that leaves the camera alone.
    graph.setView({ x: 1, y: 2, zoom: 0 });
    resize({ width: 900, height: 700 });
    expectView(graph.getView(), { x: 1, y: 2, zoom: 0 });
    graph.destroy();
  });

  it("frames fitBounds in the area the insets leave uncovered", async () => {
    const { graph, arrive } = harness(REAL);
    await arrive();
    const box = { minX: 100, minY: 200, maxX: 300, maxY: 300 };
    const insets = { left: 400, top: 0, right: 0, bottom: 200 };
    graph.fitBounds(box, { padding: 20, insets });
    const view = graph.getView();
    const scale = 2 ** view.zoom;
    // The box centre lands at the centre of the uncovered area, x 400..1200
    // and y 0..600, not at the canvas centre.
    expect((200 - view.x) * scale + REAL.width / 2).toBeCloseTo(800, 6);
    expect((250 - view.y) * scale + REAL.height / 2).toBeCloseTo(300, 6);
    // And it fits that area inside the padding: 760 x 560 pixels.
    expect(Math.min(760 / 200, 560 / 100)).toBeCloseTo(scale, 6);
    graph.destroy();
  });

  it("lets a later fitBounds replace the automatic first fit", async () => {
    const { graph, arrive } = harness(REAL);
    const box = { minX: 0, minY: 0, maxX: 10, maxY: 10 };
    graph.fitBounds(box, { padding: 0 });
    await arrive();
    const fitted = fitViewState(box, REAL, { padding: 0 });
    expectView(graph.getView(), { x: fitted.target[0], y: fitted.target[1], zoom: fitted.zoom });
    graph.destroy();
  });

  it("refuses bounds or insets that cannot be framed", () => {
    const { graph } = harness(REAL);
    expect(() => graph.fitBounds({ minX: 0, minY: 0, maxX: Number.NaN, maxY: 1 })).toThrow(/finite/);
    expect(() => graph.fitBounds({ minX: 0, minY: 0, maxX: 1, maxY: 1 }, { insets: { left: -1 } })).toThrow(
      /insets.left/,
    );
    graph.destroy();
  });
});
