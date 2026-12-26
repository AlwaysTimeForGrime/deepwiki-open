#!/usr/bin/env node
/**
 * gpu-graph-tiles: cut a .ggraph into a static tile pyramid for a CDN.
 *
 *   gpu-graph-tiles graph.ggraph -o tiles/ [--capacity 4096] [--max-level 14] [--gzip]
 *
 * Writes tiles/manifest.json, tiles/<level>/<x>/<y>.ggtile and, for tiles with
 * more than --inline-edges edges, tiles/<level>/<x>/<y>.edges.ggtile. With
 * --gzip each tile file is gzipped and named with a .gz suffix, and the
 * manifest says so. Serve the folder from any static host and point
 * loadTiledWindowSource at the manifest.
 */

import { readFile, rm } from "node:fs/promises";
import { parseArgs } from "node:util";
import { decodeGraph } from "../src/format.ts";
import { buildTilePyramid } from "../src/tiled/build.ts";
import { writeTilePyramid } from "../src/tiled/write.ts";

const USAGE =
  "usage: gpu-graph-tiles <graph.ggraph> -o <dir> [--capacity n] [--max-level n] [--gzip]\n" +
  "\n" +
  "  --capacity      most nodes per tile before the next go a level deeper (default 4096)\n" +
  "  --max-level     deepest level, whose tiles take every remaining node (default 14)\n" +
  "  --inline-edges  most edges kept in a tile file, the rest go to its edge file (default 8192)\n" +
  "  --gzip          gzip every tile file and name it .gz, for hosts that do not compress binary\n" +
  "  --clean         delete <dir> first\n" +
  "  -h, --help      print this help";

function usage(): never {
  console.error(USAGE);
  process.exit(2);
}

function integer(value: string | undefined, fallback: number): number {
  if (value === undefined) return fallback;
  const parsed = Number(value);
  if (!Number.isInteger(parsed)) usage();
  return parsed;
}

async function main(): Promise<void> {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      out: { type: "string", short: "o" },
      capacity: { type: "string" },
      "max-level": { type: "string" },
      "inline-edges": { type: "string" },
      gzip: { type: "boolean" },
      clean: { type: "boolean" },
      help: { type: "boolean", short: "h" },
    },
  });
  if (values.help) {
    console.log(USAGE);
    return;
  }
  if (!values.out || positionals.length !== 1) usage();
  const started = performance.now();
  const graph = decodeGraph(new Uint8Array(await readFile(positionals[0])));
  const pyramid = buildTilePyramid(graph, {
    tileCapacity: integer(values.capacity, 4096),
    maxLevel: integer(values["max-level"], 14),
    inlineEdges: integer(values["inline-edges"], 8192),
  });
  if (values.clean) await rm(values.out, { recursive: true, force: true });
  const written = await writeTilePyramid(pyramid, values.out, { gzip: values.gzip ?? false });
  const perLevel = written.levels.map(({ level, tiles }) => `${level}:${tiles}`).join(" ");
  const edgeFiles = written.levels.reduce((total, level) => total + level.edgeFiles, 0);
  const largest = Math.max(0, ...written.levels.map((level) => level.largestFile));
  const encoding = values.gzip ? " gzipped" : "";
  console.error(
    `gpu-graph-tiles: ${graph.nodeCount.toLocaleString()} nodes, ${pyramid.tiles.length.toLocaleString()} tiles ` +
      `(${perLevel}), ${edgeFiles} edge files, ${(written.writtenBytes / 1e6).toFixed(1)} MB${encoding}, ` +
      `largest file ${(largest / 1e3).toFixed(0)} KB, ` +
      `${((performance.now() - started) / 1000).toFixed(1)}s`,
  );
}

main().catch((error: unknown) => {
  console.error(`gpu-graph-tiles: ${error instanceof Error ? error.message : String(error)}`);
  process.exit(1);
});
