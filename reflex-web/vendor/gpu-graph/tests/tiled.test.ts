import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { gzipSync } from "node:zlib";
import { describe, expect, it } from "vitest";
import { createInMemoryWindowSource, type StaticGraph } from "../src/streaming/source.ts";
import { syntheticGraph } from "../src/synthetic.ts";
import { layoutGraph } from "../src/layout/index.ts";
import { buildTilePyramid, tileEdgesPath, tilePath } from "../src/tiled/build.ts";
import { decodeTile, encodeTile, withTileEdges } from "../src/tiled/format.ts";
import {
  createTiledWindowSource,
  inflateGzip,
  loadTiledWindowSource,
  type TiledWindowSourceOptions,
} from "../src/tiled/source.ts";
import { writeTilePyramid } from "../src/tiled/write.ts";

function laidOut(nodeCount: number): StaticGraph {
  const prepared = syntheticGraph({ nodeCount, seed: 7 });
  const { positions, lodRank } = layoutGraph(prepared.nodeCount, prepared.edges);
  const ids = new Uint32Array(prepared.nodeCount);
  // Ids that are not indices, so a mix-up between the two shows.
  for (let node = 0; node < prepared.nodeCount; node += 1) ids[node] = 1_000_000 + node * 3;
  return {
    nodeCount: prepared.nodeCount,
    ids,
    positions,
    lodRank,
    labelAt: (node) => `n${node}`,
    edgeCount: prepared.edges.length / 2,
    edges: prepared.edges,
  };
}

function servedFrom(
  pyramid: ReturnType<typeof buildTilePyramid>,
  options: Pick<TiledWindowSourceOptions, "detail" | "anchorLevels" | "edgeFileLevels" | "refineLevels"> = {},
) {
  const files = new Map<string, Uint8Array>();
  for (const tile of pyramid.tiles) {
    files.set(tilePath(tile.level, tile.x, tile.y), tile.bytes);
    if (tile.edgeBytes) files.set(tileEdgesPath(tile.level, tile.x, tile.y), tile.edgeBytes);
  }
  const requested: string[] = [];
  const source = createTiledWindowSource({
    manifest: pyramid.manifest,
    ...options,
    loadTile: async (path) => {
      requested.push(path);
      const bytes = files.get(path);
      if (!bytes) throw new Error(`no tile ${path}`);
      return bytes.slice().buffer;
    },
  });
  return { source, requested };
}

function edgeSet(window: { ids: Uint32Array; edges: Uint32Array; edgeCount: number }) {
  const set = new Set<string>();
  for (let edge = 0; edge < window.edgeCount; edge += 1) {
    const a = window.ids[window.edges[edge * 2]];
    const b = window.ids[window.edges[edge * 2 + 1]];
    set.add(a < b ? `${a}-${b}` : `${b}-${a}`);
  }
  return set;
}

describe(".ggtile format", () => {
  it("round-trips every column", () => {
    const bytes = encodeTile({
      nodeCount: 2,
      ids: Uint32Array.from([7, 9]),
      positions: Float32Array.from([1, 2, 3, 4]),
      lodRank: Uint32Array.from([0, 5]),
      radii: Float32Array.from([1.5, 2.5]),
      colors: Uint8Array.from([1, 2, 3, 4, 5, 6, 7, 8]),
      categories: Uint16Array.from([3, 1]),
      labels: ["alpha", null],
      edgeCount: 1,
      edgeOwner: Uint32Array.from([1]),
      edgeOther: Uint32Array.from([42]),
    });
    const tile = decodeTile(bytes);
    expect([...tile.ids]).toEqual([7, 9]);
    expect([...tile.positions]).toEqual([1, 2, 3, 4]);
    expect([...(tile.radii ?? [])]).toEqual([1.5, 2.5]);
    expect([...(tile.colors ?? [])]).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    expect([...(tile.categories ?? [])]).toEqual([3, 1]);
    expect(tile.labelAt?.(0)).toBe("alpha");
    expect(tile.labelAt?.(1)).toBeNull();
    expect([...tile.edgeOwner]).toEqual([1]);
    expect([...tile.edgeOther]).toEqual([42]);
  });

  it("rejects a truncated tile and an owner outside the tile", () => {
    const good = encodeTile({
      nodeCount: 1,
      ids: Uint32Array.from([1]),
      positions: Float32Array.from([0, 0]),
      lodRank: Uint32Array.from([0]),
      edgeCount: 1,
      edgeOwner: Uint32Array.from([0]),
      edgeOther: Uint32Array.from([2]),
    });
    expect(() => decodeTile(good.slice(0, good.length - 4))).toThrow(/truncated/);
    const bad = good.slice();
    new DataView(bad.buffer).setUint32(20 + 4 + 8 + 4, 5, true);
    expect(() => decodeTile(bad)).toThrow(/outside/);
  });
});

describe("tile pyramid", () => {
  const graph = laidOut(3000);
  const pyramid = buildTilePyramid(graph, { tileCapacity: 64, maxLevel: 10 });

  it("puts every node in exactly one tile and every edge but self-loops once", () => {
    const seen = new Set<number>();
    let edges = 0;
    for (const tile of pyramid.tiles) {
      const decoded = decodeTile(tile.bytes);
      for (const id of decoded.ids) {
        expect(seen.has(id)).toBe(false);
        seen.add(id);
      }
      expect(decoded.nodeCount).toBeLessThanOrEqual(
        tile.level === pyramid.manifest.maxLevel ? graph.nodeCount : 64,
      );
      edges += decoded.edgeCount;
    }
    expect(seen.size).toBe(graph.nodeCount);
    // Self-loops draw nothing and are not stored.
    let loops = 0;
    for (let edge = 0; edge < graph.edgeCount; edge += 1) {
      if (graph.edges[edge * 2] === graph.edges[edge * 2 + 1]) loops += 1;
    }
    expect(loops).toBeGreaterThan(0);
    expect(edges).toBe(graph.edgeCount - loops);
  });

  it("fills level 0 with the most important nodes", () => {
    const root = pyramid.tiles.find((tile) => tile.level === 0);
    const decoded = decodeTile(root!.bytes);
    expect([...decoded.lodRank]).toEqual(Array.from({ length: 64 }, (_, rank) => rank));
  });

  it("refuses duplicate ids", () => {
    const duplicate = { ...graph, ids: new Uint32Array(graph.nodeCount) };
    expect(() => buildTilePyramid(duplicate)).toThrow(/appears twice/);
  });
});

describe("tiled window source", () => {
  const graph = laidOut(3000);
  const pyramid = buildTilePyramid(graph, { tileCapacity: 64, maxLevel: 10 });
  const extent = pyramid.manifest.extent;
  /** A box an eighth of the extent wide around the least important node:
   *  answered at the deepest level, with nodes and edges in it. The
   *  extent's center is empty. */
  const smallBox = () => {
    const last = graph.lodRank.indexOf(graph.nodeCount - 1);
    const cx = graph.positions[last * 2];
    const cy = graph.positions[last * 2 + 1];
    const half = (extent.maxX - extent.minX) / 16;
    return { minX: cx - half, minY: cy - half, maxX: cx + half, maxY: cy + half };
  };

  it("answers like the in-memory source once the box reaches the deepest level", async () => {
    const memory = createInMemoryWindowSource(graph);
    // Anchors off: the in-memory source has no edges leaving the box.
    const { source } = servedFrom(pyramid, { anchorLevels: -1 });
    const bounds = smallBox();
    const request = { bounds, maxNodes: 100_000, maxEdges: 100_000 };
    const expected = await memory.fetchWindow(request);
    const actual = await source.fetchWindow(request);
    expect(source.levelFor(bounds)).toBe(pyramid.manifest.maxLevel);
    expect(expected.nodeCount).toBeGreaterThan(0);
    expect(expected.edgeCount).toBeGreaterThan(0);
    expect([...actual.ids]).toEqual([...expected.ids]);
    expect(edgeSet(actual)).toEqual(edgeSet(expected));
    expect(actual.hasMore).toBe(false);
  });

  it("serves the top-ranked nodes of a zoomed-out box from coarse tiles only", async () => {
    const { source, requested } = servedFrom(pyramid, { detail: 1, anchorLevels: 0 });
    const { originX, originY, size } = pyramid.manifest;
    const root = { minX: originX, minY: originY, maxX: originX + size, maxY: originY + size };
    const window = await source.fetchWindow({ bounds: root, maxNodes: 50, maxEdges: 1000 });
    expect(requested).toEqual([tilePath(0, 0, 0)]);
    expect(window.nodeCount).toBe(50);
    expect(window.hasMore).toBe(true);
    expect(window.isComplete).toBe(false);
    const ranks = [...window.ids].map((id) => graph.lodRank[(id - 1_000_000) / 3]);
    expect(ranks).toEqual(Array.from({ length: 50 }, (_, rank) => rank));
    expect(window.labelAt?.(0)).toBe(`n${(window.ids[0] - 1_000_000) / 3}`);
  });

  it("cuts every mid-zoom window at one rank, so no tile border shows as a change in density", async () => {
    const rankOfId = (id: number) => graph.lodRank[(id - 1_000_000) / 3];
    const half = (extent.maxX - extent.minX) / 5;
    // Boxes over the dense center and the sparse rim, each spanning tiles
    // that filled and tiles that did not.
    const centers: Array<[number, number]> = [
      [(extent.minX + extent.maxX) / 2, (extent.minY + extent.maxY) / 2],
      [extent.minX + half, extent.minY + half],
      [extent.maxX - half, (extent.minY + extent.maxY) / 2],
    ];
    for (const [cx, cy] of centers) {
      const bounds = { minX: cx - half, minY: cy - half, maxX: cx + half, maxY: cy + half };
      for (const maxNodes of [40, 400, 100_000]) {
        const { source } = servedFrom(pyramid, { detail: 1, anchorLevels: -1 });
        const window = await source.fetchWindow({ bounds, maxNodes, maxEdges: 0 });
        const inBox: number[] = [];
        for (let node = 0; node < graph.nodeCount; node += 1) {
          const x = graph.positions[node * 2];
          const y = graph.positions[node * 2 + 1];
          if (x >= bounds.minX && x <= bounds.maxX && y >= bounds.minY && y <= bounds.maxY) {
            inBox.push(graph.lodRank[node]);
          }
        }
        inBox.sort((a, b) => a - b);
        // The window is exactly the box's top ranks: nothing skipped above
        // its last node, whichever tile a node is stored in.
        const ranks = [...window.ids].map(rankOfId);
        expect(window.nodeCount).toBeGreaterThan(0);
        expect(window.nodeCount).toBeLessThanOrEqual(maxNodes);
        expect(ranks).toEqual(inBox.slice(0, window.nodeCount));
        expect(window.hasMore).toBe(window.nodeCount < inBox.length);
      }
    }
  });

  it("deepens a window only while its tiles fit in the tile cache", async () => {
    const bounds = { minX: extent.minX, minY: extent.minY, maxX: extent.maxX, maxY: extent.maxY };
    const request = { bounds, maxNodes: 100_000, maxEdges: 0 };
    const servedWith = (cacheTiles: number) => {
      const { manifest } = pyramid;
      const files = new Map(pyramid.tiles.map((tile) => [tilePath(tile.level, tile.x, tile.y), tile.bytes]));
      const requested = new Set<string>();
      const source = createTiledWindowSource({
        manifest,
        detail: 1,
        anchorLevels: -1,
        cacheTiles,
        loadTile: async (path) => {
          requested.add(path);
          return files.get(path)?.slice().buffer ?? new ArrayBuffer(0);
        },
      });
      return { source, requested };
    };
    const roomy = servedWith(100_000);
    const deep = await roomy.source.fetchWindow(request);
    const tight = servedWith(1);
    const shallow = await tight.source.fetchWindow(request);
    // Room in the cache lets the window load deeper tiles and take more.
    expect(roomy.requested.size).toBeGreaterThan(tight.requested.size);
    expect(deep.nodeCount).toBeGreaterThan(shallow.nodeCount);
    // Either way the window is the box's top ranks.
    const ranks = [...shallow.ids].map((id) => graph.lodRank[(id - 1_000_000) / 3]);
    expect(ranks).toEqual(Array.from({ length: shallow.nodeCount }, (_, rank) => rank));
  });

  it("keeps the budget when a tile file holds no nodes", async () => {
    const empty = encodeTile({
      nodeCount: 0,
      ids: new Uint32Array(0),
      positions: new Float32Array(0),
      lodRank: new Uint32Array(0),
      edgeCount: 0,
      edgeOwner: new Uint32Array(0),
      edgeOther: new Uint32Array(0),
    });
    const files = new Map(pyramid.tiles.map((tile) => [tilePath(tile.level, tile.x, tile.y), tile.bytes]));
    const source = createTiledWindowSource({
      manifest: pyramid.manifest,
      detail: 1,
      anchorLevels: -1,
      // This box is answered at level 1, so level 4 is the last a window
      // deepens to. Its tiles are corrupt and empty.
      loadTile: async (path) => (path.startsWith("4/") ? empty : files.get(path))!.slice().buffer,
    });
    // Read as holding nothing back, an empty tile cannot turn the cut into
    // NaN, which would take every loaded node past the budget.
    const window = await source.fetchWindow({ bounds: extent, maxNodes: 1500, maxEdges: 0 });
    expect(window.nodeCount).toBe(1500);
    expect(window.hasMore).toBe(true);
  });

  it("brings in the anchors that edges from a small box lead to", async () => {
    const bounds = smallBox();
    const request = { bounds, maxNodes: 100_000, maxEdges: 100_000 };
    const boxOnly = await servedFrom(pyramid, { anchorLevels: -1 }).source.fetchWindow(request);
    const anchored = await servedFrom(pyramid).source.fetchWindow(request);

    // The box's nodes come first and are unchanged.
    expect([...anchored.ids.subarray(0, boxOnly.nodeCount)]).toEqual([...boxOnly.ids]);
    const extra = anchored.nodeCount - boxOnly.nodeCount;
    expect(extra).toBeGreaterThan(0);

    // Every node added is outside the box, an anchor of levels 0 to 2, and
    // reached by an edge from a box node.
    const anchorIds = new Set<number>();
    for (const tile of pyramid.tiles) {
      if (tile.level > 2) continue;
      for (const id of decodeTile(tile.bytes).ids) anchorIds.add(id);
    }
    const reached = new Set<number>();
    for (let edge = 0; edge < anchored.edgeCount; edge += 1) {
      const a = anchored.edges[edge * 2];
      const b = anchored.edges[edge * 2 + 1];
      if (a < boxOnly.nodeCount && b >= boxOnly.nodeCount) reached.add(b);
      if (b < boxOnly.nodeCount && a >= boxOnly.nodeCount) reached.add(a);
    }
    for (let index = boxOnly.nodeCount; index < anchored.nodeCount; index += 1) {
      const x = anchored.positions[index * 2];
      const y = anchored.positions[index * 2 + 1];
      expect(x < bounds.minX || x > bounds.maxX || y < bounds.minY || y > bounds.maxY).toBe(true);
      expect(anchorIds.has(anchored.ids[index])).toBe(true);
      expect(reached.has(index)).toBe(true);
    }

    // Every edge is a real edge of the graph, and the box-only edges remain.
    const real = edgeSet({ ids: graph.ids, edges: graph.edges, edgeCount: graph.edgeCount });
    const anchoredEdges = edgeSet(anchored);
    for (const edge of anchoredEdges) expect(real.has(edge)).toBe(true);
    for (const edge of edgeSet(boxOnly)) expect(anchoredEdges.has(edge)).toBe(true);
  });

  it("keeps coarse tiles small and loads their edge files only when zoomed in", async () => {
    const split = buildTilePyramid(graph, { tileCapacity: 64, maxLevel: 10, inlineEdges: 16 });
    expect(split.manifest.edgeFiles.flat().length).toBeGreaterThan(0);
    const { originX, originY, size } = split.manifest;
    const root = { minX: originX, minY: originY, maxX: originX + size, maxY: originY + size };
    const far = servedFrom(split, { detail: 1 });
    const overview = await far.source.fetchWindow({ bounds: root, maxNodes: 64, maxEdges: 100_000 });
    expect(far.requested.some((path) => path.endsWith(".edges.ggtile"))).toBe(false);
    expect(overview.edgeCount).toBeLessThanOrEqual(16);

    // Deep inside, every edge among the drawn nodes is back.
    const memory = createInMemoryWindowSource(graph);
    const near = servedFrom(split, { anchorLevels: -1 });
    const bounds = smallBox();
    const request = { bounds, maxNodes: 100_000, maxEdges: 100_000 };
    const expected = await memory.fetchWindow(request);
    const actual = await near.source.fetchWindow(request);
    expect(near.requested.some((path) => path.endsWith(".edges.ggtile"))).toBe(true);
    expect(edgeSet(actual)).toEqual(edgeSet(expected));
  });

  it("holds the whole graph at an overview when refinement and edge files are unlimited", async () => {
    const split = buildTilePyramid(graph, { tileCapacity: 64, maxLevel: 10, inlineEdges: 16 });
    const { originX, originY, size } = split.manifest;
    const request = {
      bounds: { minX: originX, minY: originY, maxX: originX + size, maxY: originY + size },
      maxNodes: 100_000,
      maxEdges: 100_000,
    };
    const { source } = servedFrom(split, { detail: 1, anchorLevels: -1, edgeFileLevels: 0, refineLevels: Infinity });

    const actual = await source.fetchWindow(request);

    const expected = await createInMemoryWindowSource(graph).fetchWindow(request);
    expect([...actual.ids]).toEqual([...expected.ids]);
    expect(edgeSet(actual)).toEqual(edgeSet(expected));
    expect(actual.hasMore).toBe(false);
    expect(actual.isComplete).toBe(true);
  });

  it("fetches a shared tile once and survives one waiter aborting", async () => {
    let calls = 0;
    const files = new Map(pyramid.tiles.map((tile) => [tilePath(tile.level, tile.x, tile.y), tile.bytes]));
    const source = createTiledWindowSource({
      manifest: pyramid.manifest,
      loadTile: async (path) => {
        calls += 1;
        await new Promise((resolve) => setTimeout(resolve, 5));
        return files.get(path)!.slice().buffer;
      },
    });
    const aborted = new AbortController();
    const first = source.fetchWindow({ bounds: extent, maxNodes: 10, maxEdges: 10, signal: aborted.signal });
    const second = source.fetchWindow({ bounds: extent, maxNodes: 10, maxEdges: 10 });
    aborted.abort();
    await expect(first).rejects.toMatchObject({ name: "AbortError" });
    expect((await second).nodeCount).toBe(10);
    // One fetch per distinct tile, though two windows asked for each.
    expect(calls).toBe(source.cachedTileCount());
  });

  it("starts a fresh fetch after every waiter aborted", async () => {
    const files = new Map(pyramid.tiles.map((tile) => [tilePath(tile.level, tile.x, tile.y), tile.bytes]));
    const source = createTiledWindowSource({
      manifest: pyramid.manifest,
      loadTile: async (path, signal) => {
        await new Promise((resolve) => setTimeout(resolve, 5));
        if (signal.aborted) throw new DOMException("aborted", "AbortError");
        return files.get(path)!.slice().buffer;
      },
    });
    const aborted = new AbortController();
    const first = source.fetchWindow({ bounds: extent, maxNodes: 10, maxEdges: 10, signal: aborted.signal });
    aborted.abort();
    await expect(first).rejects.toMatchObject({ name: "AbortError" });
    expect((await source.fetchWindow({ bounds: extent, maxNodes: 10, maxEdges: 10 })).nodeCount).toBe(10);
  });
});

describe("tile pyramid manifest options", () => {
  const graph = laidOut(800);

  it("numbers nodes by index when the graph has no ids", () => {
    const { ids: _ids, ...noIds } = graph;
    const pyramid = buildTilePyramid(noIds, { tileCapacity: 64, maxLevel: 6 });
    const seen = pyramid.tiles.flatMap((tile) => [...decodeTile(tile.bytes).ids]).sort((a, b) => a - b);
    expect(seen).toEqual(Array.from({ length: graph.nodeCount }, (_, index) => index));
  });

  it("records a home box that the source reports as its extent", async () => {
    const home = { minX: 0, minY: 0, maxX: 10, maxY: 20 };
    const pyramid = buildTilePyramid(graph, { tileCapacity: 64, maxLevel: 6, home });
    expect(pyramid.manifest.home).toEqual(home);
    expect(await servedFrom(pyramid).source.extent()).toEqual(home);
    const plain = buildTilePyramid(graph, { tileCapacity: 64, maxLevel: 6 });
    expect(await servedFrom(plain).source.extent()).toEqual(plain.manifest.extent);
    expect(() => buildTilePyramid(graph, { home: { minX: 1, minY: 0, maxX: 0, maxY: 1 } })).toThrow(/home/);
  });

  it("refuses a manifest whose tile lists name tiles a level cannot hold", () => {
    const { manifest } = buildTilePyramid(graph, { tileCapacity: 64, maxLevel: 6 });
    const loadTile = async () => new ArrayBuffer(0);
    const open = (patch: Partial<typeof manifest>) =>
      createTiledWindowSource({ manifest: { ...manifest, ...patch }, loadTile });
    expect(() => open({})).not.toThrow();
    const level2 = (codes: number[]) => manifest.tiles.map((list, level) => (level === 2 ? codes : list));
    expect(() => open({ tiles: level2([16]) })).toThrow(/tiles\[2\]/);
    expect(() => open({ tiles: level2([1, 1]) })).toThrow(/repeated/);
    expect(() => open({ tiles: level2([0.5]) })).toThrow(/invalid/);
    expect(() => open({ tiles: level2(Array.from({ length: 17 }, (_, i) => i)) })).toThrow(/at most 16/);
    expect(() => open({ tiles: manifest.tiles.slice(0, -1) })).toThrow(/levels/);
    expect(() => open({ maxLevel: 1.5 })).toThrow(/maxLevel/);
    expect(() => open({ edgeFiles: manifest.edgeFiles.map(() => [-1]) })).toThrow(/edgeFiles\[0\]/);
  });
});

describe("withTileEdges", () => {
  const tile = decodeTile(
    encodeTile({
      nodeCount: 3,
      ids: Uint32Array.from([1, 2, 3]),
      positions: new Float32Array(6),
      lodRank: Uint32Array.from([0, 1, 2]),
      edgeCount: 2,
      edgeOwner: Uint32Array.from([0, 1]),
      edgeOther: Uint32Array.from([9, 8]),
    }),
  );

  it("appends overflow edges after the inline ones", () => {
    const merged = withTileEdges(tile, {
      edgeCount: 2,
      edgeOwner: Uint32Array.from([1, 2]),
      edgeOther: Uint32Array.from([7, 6]),
    });
    expect([...merged.edgeOwner]).toEqual([0, 1, 1, 2]);
    expect([...merged.edgeOther]).toEqual([9, 8, 7, 6]);
  });

  it("refuses overflow edges whose owners start before the inline ones end", () => {
    expect(() =>
      withTileEdges(tile, { edgeCount: 1, edgeOwner: Uint32Array.from([0]), edgeOther: Uint32Array.from([5]) }),
    ).toThrow(/owners start before/);
  });
});

describe("gzip tile pyramids", () => {
  const graph = laidOut(3000);
  const pyramid = buildTilePyramid(graph, { tileCapacity: 64, maxLevel: 10, inlineEdges: 16 });

  async function writtenTo(gzip: boolean) {
    const dir = await mkdtemp(join(tmpdir(), "gpu-graph-tiles-"));
    const result = await writeTilePyramid(pyramid, dir, { gzip });
    return { dir, result };
  }

  /** A fetch over the folder, as a static host with no Content-Encoding
   *  would serve it. */
  function folderFetch(dir: string, requested: string[]): typeof fetch {
    return (async (input: string | URL) => {
      const path = new URL(String(input)).pathname.replace(/^\/tiles\//, "");
      requested.push(path);
      try {
        return new Response(await readFile(join(dir, path)));
      } catch {
        return new Response(null, { status: 404 });
      }
    }) as typeof fetch;
  }

  it("writes .gz files, records the encoding, and the loader inflates them", async () => {
    const { dir, result } = await writtenTo(true);
    try {
      const manifest = JSON.parse(await readFile(join(dir, "manifest.json"), "utf8"));
      expect(manifest.encoding).toBe("gzip");
      const root = await readFile(join(dir, tilePath(0, 0, 0, "gzip")));
      expect([root[0], root[1]]).toEqual([0x1f, 0x8b]);
      const edgeFiles = result.levels.reduce((total, level) => total + level.edgeFiles, 0);
      expect(edgeFiles).toBe(pyramid.manifest.edgeFiles.flat().length);
      expect(result.files).toBe(pyramid.tiles.length + edgeFiles + 1);
      expect(result.levels.map((level) => level.tiles)).toEqual(pyramid.manifest.tiles.map((codes) => codes.length));

      const requested: string[] = [];
      // Anchors off: the in-memory source has no edges leaving the box.
      const source = await loadTiledWindowSource("http://cdn.test/tiles/manifest.json", {
        anchorLevels: -1,
        fetch: folderFetch(dir, requested),
      });
      const memory = createInMemoryWindowSource(graph);
      const extent = pyramid.manifest.extent;
      const cx = (extent.minX + extent.maxX) / 2;
      const cy = (extent.minY + extent.maxY) / 2;
      const half = (extent.maxX - extent.minX) / 64;
      const request = {
        bounds: { minX: cx - half, minY: cy - half, maxX: cx + half, maxY: cy + half },
        maxNodes: 100_000,
        maxEdges: 100_000,
      };
      const actual = await source.fetchWindow(request);
      const expected = await memory.fetchWindow(request);
      expect(requested.filter((path) => path !== "manifest.json").every((path) => path.endsWith(".gz"))).toBe(true);
      expect(requested.some((path) => path.endsWith(".edges.ggtile.gz"))).toBe(true);
      expect([...actual.ids]).toEqual([...expected.ids]);
      expect(edgeSet(actual)).toEqual(edgeSet(expected));
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("writes plain files and no encoding without gzip", async () => {
    const { dir, result } = await writtenTo(false);
    try {
      const manifest = JSON.parse(await readFile(join(dir, "manifest.json"), "utf8"));
      expect(manifest.encoding).toBeUndefined();
      const root = await readFile(join(dir, tilePath(0, 0, 0)));
      expect(decodeTile(root).nodeCount).toBe(64);
      expect(result.levels[0].rawBytes).toBe(result.levels[0].writtenBytes);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("accepts tile bytes a host already inflated", async () => {
    const inflated = await inflateGzip(gzipSync(pyramid.tiles[0].bytes));
    expect(hexPrefix(inflated)).toBe(hexPrefix(pyramid.tiles[0].bytes));
    expect(await inflateGzip(pyramid.tiles[0].bytes)).toEqual(pyramid.tiles[0].bytes);
  });
});

function hexPrefix(bytes: Uint8Array): string {
  return Buffer.from(bytes.subarray(0, 64)).toString("hex");
}
