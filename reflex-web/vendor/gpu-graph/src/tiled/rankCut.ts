/**
 * Rank arithmetic over the tiles of a window's box. A tile stores its nodes
 * in ascending global rank, so the nodes of a tile inside the box are too,
 * and counting the box's nodes down to a rank is a binary search per tile.
 */

import { boundsContain, type ViewportBounds } from "../bounds.ts";
import type { GraphTile } from "./format.ts";

/** A loaded tile and its nodes inside the box, as tile-local indices in
 *  ascending rank: a tile stores its nodes in rank order. */
export interface BoxTile {
  tile: GraphTile;
  inBox: Uint32Array;
}

export function boxTileOf(tile: GraphTile, bounds: ViewportBounds): BoxTile {
  const inBox = new Uint32Array(tile.nodeCount);
  let count = 0;
  for (let local = 0; local < tile.nodeCount; local += 1) {
    if (boundsContain(bounds, tile.positions[local * 2], tile.positions[local * 2 + 1])) inBox[count++] = local;
  }
  return { tile, inBox: inBox.subarray(0, count) };
}

/** How many of a box tile's nodes rank at or below ``rank``. */
function countThrough({ tile, inBox }: BoxTile, rank: number): number {
  let low = 0;
  let high = inBox.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (tile.lodRank[inBox[middle]] <= rank) low = middle + 1;
    else high = middle;
  }
  return low;
}

/** The rank of the box's node number ``budget + 1``, counting from the
 *  most important: the first rank the budget cannot take. ``Infinity``
 *  when every node fits. Found by bisecting on rank, as each tile's ranks
 *  are already sorted. */
export function reachOf(boxTiles: BoxTile[], budget: number): number {
  let total = 0;
  let high = 0;
  for (const box of boxTiles) {
    total += box.inBox.length;
    if (box.inBox.length > 0) high = Math.max(high, box.tile.lodRank[box.inBox[box.inBox.length - 1]]);
  }
  if (total <= budget) return Infinity;
  let low = 0;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    let count = 0;
    for (const box of boxTiles) count += countThrough(box, middle);
    if (count > budget) high = middle;
    else low = middle + 1;
  }
  return low;
}
