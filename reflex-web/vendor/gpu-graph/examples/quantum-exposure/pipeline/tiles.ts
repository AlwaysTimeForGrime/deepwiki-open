/**
 * Cut quantum-exposure.ggraph into a gzipped static tile pyramid for the
 * viewer.
 *
 *   node --experimental-strip-types tiles.ts <build dir> <site dir>
 *
 * Writes <site dir>/data/tiles/manifest.json and gzipped tiles named
 * <level>/<x>/<y>.ggtile.gz. Gzipped ahead of time because a CDN only
 * compresses content types it knows, and binary tiles are not one of them.
 * The manifest says so, and gpu-graph's tile source inflates them. The
 * manifest also carries the home box the viewer opens on.
 *
 * Node ids in the tiles are drawn-node indices (row order of the .ggraph),
 * the same numbering as the details files written by app_data.py.
 */

import { readFile, rm } from "node:fs/promises";
import { join } from "node:path";
import { decodeGraph } from "../../../src/format.ts";
import { buildTilePyramid } from "../../../src/tiled/build.ts";
import { writeTilePyramid } from "../../../src/tiled/write.ts";

const TILE_CAPACITY = 2048;
const MAX_LEVEL = 14;
const INLINE_EDGES = 6144;

/** The box the viewer opens on, centered on the main component rather than
 *  on the ring of tiny disconnected ones around it: the median position of
 *  the 20,000 most important packages, reaching 2.5 times the wider
 *  quartile on each side. The 10th and 90th percentiles already fall in the
 *  ring, so quartiles are what measure the main component. */
function homeView(graph: { nodeCount: number; positions: Float32Array; lodRank: Uint32Array }) {
  const xs: number[] = [];
  const ys: number[] = [];
  for (let index = 0; index < graph.nodeCount; index += 1) {
    if (graph.lodRank[index] >= 20_000) continue;
    xs.push(graph.positions[index * 2]);
    ys.push(graph.positions[index * 2 + 1]);
  }
  xs.sort((a, b) => a - b);
  ys.sort((a, b) => a - b);
  const at = (values: number[], fraction: number) => values[Math.floor(fraction * (values.length - 1))];
  const span = (values: number[]) => {
    const center = at(values, 0.5);
    const half = 2.5 * Math.max(center - at(values, 0.25), at(values, 0.75) - center);
    return [center - half, center + half] as const;
  };
  const [minX, maxX] = span(xs);
  const [minY, maxY] = span(ys);
  return { minX, minY, maxX, maxY };
}

async function main(): Promise<void> {
  const [buildDir, siteDir] = process.argv.slice(2);
  if (!buildDir || !siteDir) {
    console.error("usage: tiles.ts <build dir> <site dir>");
    process.exit(2);
  }
  const graph = decodeGraph(new Uint8Array(await readFile(join(buildDir, "quantum-exposure.ggraph"))));
  // Tile node ids are drawn-node indices, the builder's default.
  const { ids: _ids, ...positional } = graph;
  const pyramid = buildTilePyramid(positional, {
    tileCapacity: TILE_CAPACITY,
    maxLevel: MAX_LEVEL,
    inlineEdges: INLINE_EDGES,
    home: homeView(graph),
  });
  const out = join(siteDir, "data", "tiles");
  await rm(out, { recursive: true, force: true });
  const written = await writeTilePyramid(pyramid, out, { gzip: true });
  const raw = written.levels.reduce((sum, level) => sum + level.rawBytes, 0);
  const largest = Math.max(...written.levels.map((level) => level.largestFile));
  const perLevel = written.levels.map((level) => `${level.level}:${level.tiles}`).join(" ");
  console.error(
    `tiles: ${written.files} files (${perLevel}), ${(raw / 1e6).toFixed(1)} MB raw, ` +
      `${(written.writtenBytes / 1e6).toFixed(1)} MB gzipped, largest ${(largest / 1e3).toFixed(0)} KB gzipped`,
  );
}

main().catch((error: unknown) => {
  console.error(error instanceof Error ? (error.stack ?? error.message) : String(error));
  process.exit(1);
});
