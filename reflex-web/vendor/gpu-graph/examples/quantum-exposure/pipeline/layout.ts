/**
 * Lay out the exposure graph that build.py prepared and write it as .ggraph.
 *
 *   node --experimental-strip-types --max-old-space-size=12000 \
 *     layout.ts <build dir>
 *
 * Reads <build dir>/layout-input and writes:
 *
 *   quantum-exposure.ggraph   positions, rank, color, exposure bucket, label
 *   layout/positions.f32      x, y per drawn node, for tiles.ts
 *   layout/lod_rank.u32       0 is the most important node
 *
 * Rank: seeds first, then by how many packages depend on each one directly, so
 * a zoomed-out view shows the crypto libraries and the hubs of each ecosystem.
 * Color and category: the exposure distance, capped at 5 hops, with packages
 * that reach no seed in their own neutral bucket.
 */

import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { encodeGraph } from "../../../src/format.ts";
import { layoutGraph } from "../../../src/layout/index.ts";
import { BUCKET_COLORS, bucketOf } from "./exposure.ts";

async function readColumn<T>(
  path: string,
  make: (buffer: ArrayBuffer, offset: number, length: number) => T,
  bytesPer: number,
): Promise<T> {
  const bytes = await readFile(path);
  if (bytes.byteLength % bytesPer !== 0) {
    throw new Error(`${path} is ${bytes.byteLength} bytes, not a multiple of ${bytesPer}`);
  }
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return make(copy.buffer, 0, bytes.byteLength / bytesPer);
}

async function readLines(path: string, expected: number): Promise<string[]> {
  const text = await readFile(path, "utf8");
  const lines = text.split("\n");
  if (lines.at(-1) === "") lines.pop();
  if (lines.length !== expected) {
    throw new Error(`${path} has ${lines.length} lines, expected ${expected}`);
  }
  return lines;
}

async function main(): Promise<void> {
  const buildDir = process.argv[2];
  if (!buildDir) {
    console.error("usage: layout.ts <build dir>");
    process.exit(2);
  }
  const input = join(buildDir, "layout-input");
  const edges = await readColumn(join(input, "edges.u32"), (b, o, l) => new Uint32Array(b, o, l), 4);
  const distance = await readColumn(join(input, "distance.u8"), (b, o, l) => new Uint8Array(b, o, l), 1);
  const dependents = await readColumn(join(input, "dependents.u32"), (b, o, l) => new Uint32Array(b, o, l), 4);
  const nodeCount = distance.length;
  if (dependents.length !== nodeCount) throw new Error("dependents and distance disagree on node count");
  for (let index = 0; index < edges.length; index += 1) {
    if (edges[index] >= nodeCount) throw new Error(`edge endpoint ${edges[index]} >= ${nodeCount}`);
  }
  const names = await readLines(join(input, "names.txt"), nodeCount);
  const edgeCount = edges.length / 2;
  console.error(`layout: ${nodeCount.toLocaleString()} nodes, ${edgeCount.toLocaleString()} edges`);

  const result = layoutGraph(nodeCount, edges, {
    onProgress: ({ stage, nodes, seconds }) =>
      console.error(`  ${seconds.toFixed(1).padStart(7)}s  ${stage.padEnd(8)} ${nodes.toLocaleString()} nodes`),
  });

  const order = new Uint32Array(nodeCount);
  for (let index = 0; index < nodeCount; index += 1) order[index] = index;
  order.sort((a, b) => {
    const seedA = distance[a] === 0 ? 0 : 1;
    const seedB = distance[b] === 0 ? 0 : 1;
    return seedA - seedB || dependents[b] - dependents[a] || a - b;
  });
  const lodRank = new Uint32Array(nodeCount);
  for (let rank = 0; rank < nodeCount; rank += 1) lodRank[order[rank]] = rank;

  const colors = new Uint8Array(nodeCount * 4);
  const categories = new Uint16Array(nodeCount);
  const radii = new Float32Array(nodeCount);
  for (let index = 0; index < nodeCount; index += 1) {
    const bucket = bucketOf(distance[index]);
    categories[index] = bucket;
    colors.set(BUCKET_COLORS[bucket], index * 4);
    radii[index] = 1 + Math.log10(1 + dependents[index]) * 1.6;
  }
  // Node ids are package ids, the `id` column of packages.csv.gz.
  const ids = await readColumn(join(input, "package_ids.u32"), (b, o, l) => new Uint32Array(b, o, l), 4);
  if (ids.length !== nodeCount) throw new Error("package_ids and distance disagree on node count");

  const bytes = encodeGraph({
    nodeCount,
    ids,
    positions: result.positions,
    lodRank,
    radii,
    colors,
    categories,
    labels: names,
    edgeCount,
    edges,
  });
  await writeFile(join(buildDir, "quantum-exposure.ggraph"), bytes);
  const layoutDir = join(buildDir, "layout");
  await mkdir(layoutDir, { recursive: true });
  await writeFile(join(layoutDir, "positions.f32"), new Uint8Array(result.positions.buffer, result.positions.byteOffset, result.positions.byteLength));
  await writeFile(join(layoutDir, "lod_rank.u32"), new Uint8Array(lodRank.buffer));
  console.error(
    `layout: ${result.componentCount.toLocaleString()} components, ${result.levelCount} levels, ` +
      `${result.seconds.toFixed(1)}s, wrote ${(bytes.byteLength / 1e6).toFixed(1)} MB`,
  );
}

main().catch((error: unknown) => {
  console.error(error instanceof Error ? (error.stack ?? error.message) : String(error));
  process.exit(1);
});
