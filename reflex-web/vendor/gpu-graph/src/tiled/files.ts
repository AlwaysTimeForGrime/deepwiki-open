/**
 * Reading a tile pyramid's files: checking its manifest before any of it
 * becomes a URL, and inflating gzip-encoded tiles.
 */

import { assertBounds, type TilePyramidManifest } from "./build.ts";

/** The deepest level ``buildTilePyramid`` writes. */
const MAX_TILE_LEVEL = 24;

const GZIP_MAGIC_0 = 0x1f;
const GZIP_MAGIC_1 = 0x8b;

function isGzip(bytes: Uint8Array): boolean {
  return bytes.length >= 2 && bytes[0] === GZIP_MAGIC_0 && bytes[1] === GZIP_MAGIC_1;
}

/** Inflate a gzip file with the platform's ``DecompressionStream``. Bytes
 *  without the gzip magic number are returned as they are: a host that sent
 *  the file with ``Content-Encoding: gzip`` has already had it inflated. */
export async function inflateGzip(source: ArrayBuffer | Uint8Array): Promise<Uint8Array> {
  const bytes = source instanceof Uint8Array ? source : new Uint8Array(source);
  if (!isGzip(bytes)) return bytes;
  if (typeof DecompressionStream === "undefined") {
    throw new Error("gpu-graph: this platform has no DecompressionStream to inflate gzip tiles.");
  }
  const stream = new Blob([bytes as Uint8Array<ArrayBuffer>]).stream().pipeThrough(new DecompressionStream("gzip"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

/** Throws unless ``manifest`` is a version 1 tile manifest this reader
 *  understands. */
export function assertManifest(manifest: TilePyramidManifest): void {
  if (manifest.format !== "gpu-graph-tiles" || manifest.version !== 1) {
    throw new RangeError("Not a version 1 gpu-graph tile manifest.");
  }
  if (manifest.encoding !== undefined && manifest.encoding !== "gzip") {
    throw new RangeError(`Unsupported tile encoding ${JSON.stringify(manifest.encoding)}.`);
  }
  if (manifest.home) assertBounds("Tile manifest home", manifest.home);
  const { maxLevel } = manifest;
  if (!Number.isInteger(maxLevel) || maxLevel < 0 || maxLevel > MAX_TILE_LEVEL) {
    throw new RangeError(`Tile manifest maxLevel must be an integer from 0 to ${MAX_TILE_LEVEL}.`);
  }
  assertTileCodes("tiles", manifest.tiles, maxLevel);
  assertTileCodes("edgeFiles", manifest.edgeFiles, maxLevel);
}

/** Throws unless ``lists`` holds, per level up to ``maxLevel``, distinct
 *  integer tile codes inside that level. Codes become tile URLs, and the
 *  anchor levels are fetched whole, so a manifest must not be able to name
 *  more tiles than a level has. */
function assertTileCodes(name: string, lists: unknown, maxLevel: number): void {
  if (!Array.isArray(lists) || lists.length !== maxLevel + 1) {
    throw new RangeError(`Tile manifest ${name} must list ${maxLevel + 1} levels.`);
  }
  lists.forEach((codes: unknown, level) => {
    const count = 4 ** level;
    if (!Array.isArray(codes) || codes.length > count) {
      throw new RangeError(`Tile manifest ${name}[${level}] must list at most ${count} tiles.`);
    }
    const seen = new Set<number>();
    for (const code of codes) {
      if (!Number.isInteger(code) || code < 0 || code >= count || seen.has(code)) {
        throw new RangeError(`Tile manifest ${name}[${level}] has an invalid or repeated tile code.`);
      }
      seen.add(code);
    }
  });
}
