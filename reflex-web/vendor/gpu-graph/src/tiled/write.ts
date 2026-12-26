/**
 * Write a built tile pyramid to a folder: Node only, so it is exported from
 * ``@lodge-labs/gpu-graph/node`` and not from the browser entry point.
 *
 * With ``gzip``, every tile and edge file is gzipped and named with a
 * ``.gz`` suffix, and the manifest records ``encoding: "gzip"``. Gzipped here
 * because a static host or CDN only compresses content types it knows, and
 * binary tiles are not one of them. The tiled source inflates the files in
 * the browser.
 */

import { mkdir, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { gzipSync } from "node:zlib";
import {
  tileEdgesPath,
  tilePath,
  type TileEncoding,
  type TilePyramid,
  type TilePyramidManifest,
} from "./build.ts";

export interface WriteTilePyramidOptions {
  /** Gzip every tile and edge file (level 9) and record it in the manifest.
   *  Default false. */
  gzip?: boolean;
}

export interface TileLevelStats {
  level: number;
  tiles: number;
  edgeFiles: number;
  /** Bytes before gzip, tile and edge files together. */
  rawBytes: number;
  /** Bytes written, tile and edge files together. */
  writtenBytes: number;
  /** The largest file written at this level, in bytes. */
  largestFile: number;
}

export interface TilePyramidWriteResult {
  /** One entry per level of the manifest, level 0 first. */
  levels: TileLevelStats[];
  /** Every file written, ``manifest.json`` included. */
  files: number;
  /** Bytes written, ``manifest.json`` included. */
  writtenBytes: number;
}

function emptyLevel(level: number): TileLevelStats {
  return { level, tiles: 0, edgeFiles: 0, rawBytes: 0, writtenBytes: 0, largestFile: 0 };
}

async function writeOne(path: string, bytes: Uint8Array): Promise<void> {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, bytes);
}

/** Write ``pyramid`` under ``dir``: ``manifest.json``, ``level/x/y.ggtile``
 *  and, for tiles with overflow edges, ``level/x/y.edges.ggtile``, each with
 *  ``.gz`` appended when gzipped. Existing files at those paths are
 *  replaced, and nothing else in ``dir`` is touched. */
export async function writeTilePyramid(
  pyramid: TilePyramid,
  dir: string,
  options: WriteTilePyramidOptions = {},
): Promise<TilePyramidWriteResult> {
  const encoding: TileEncoding | undefined = options.gzip ? "gzip" : undefined;
  const levels = pyramid.manifest.tiles.map((_, level) => emptyLevel(level));
  let files = 0;
  let writtenBytes = 0;
  const write = async (stats: TileLevelStats, path: string, raw: Uint8Array) => {
    const stored = encoding === "gzip" ? gzipSync(raw, { level: 9 }) : raw;
    await writeOne(join(dir, path), stored);
    stats.rawBytes += raw.byteLength;
    stats.writtenBytes += stored.byteLength;
    stats.largestFile = Math.max(stats.largestFile, stored.byteLength);
    files += 1;
    writtenBytes += stored.byteLength;
  };
  for (const tile of pyramid.tiles) {
    const stats = levels[tile.level];
    if (!stats) throw new RangeError(`Tile level ${tile.level} is past the manifest's ${levels.length} levels.`);
    await write(stats, tilePath(tile.level, tile.x, tile.y, encoding), tile.bytes);
    stats.tiles += 1;
    if (tile.edgeBytes) {
      await write(stats, tileEdgesPath(tile.level, tile.x, tile.y, encoding), tile.edgeBytes);
      stats.edgeFiles += 1;
    }
  }
  // Whatever the pyramid's manifest said, it now describes these files.
  const manifest: TilePyramidManifest = { ...pyramid.manifest };
  delete manifest.encoding;
  if (encoding) manifest.encoding = encoding;
  const manifestBytes = new TextEncoder().encode(JSON.stringify(manifest));
  await writeOne(join(dir, "manifest.json"), manifestBytes);
  return { levels, files: files + 1, writtenBytes: writtenBytes + manifestBytes.byteLength };
}
