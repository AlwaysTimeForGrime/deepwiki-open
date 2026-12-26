/**
 * Byte-for-byte fixtures for the .ggraph, .ggtile and tile edge formats,
 * written by the 0.1 encoders. Files already on disk and on CDNs must keep
 * decoding, and the encoders must keep writing the same bytes.
 */

import { describe, expect, it } from "vitest";
import { decodeGraph, encodeGraph } from "../src/format.ts";
import { decodeTile, decodeTileEdges, encodeTile, encodeTileEdges } from "../src/tiled/format.ts";

const GRAPH_HEX =
  "474752460100000003000000020000000f0000000a000000140000001e000000000000000000803f00002040000040c0000080400000a040" +
  "0200000000000000010000000000803f00000040000040400102030405060708090a0b0c0100020003000000000000000100000001000000" +
  "02000000000000000100000001000000070000006168c3a96c6c6f00";
const TILE_HEX =
  "4747544c0100000003000000020000000f00000007000000090000000b0000000000803f0000004000004040000080400000a0400000c040" +
  "0000000005000000060000000000c03f00002040000060400102030405060708090a0b0c030001000200000000000000020000002a000000" +
  "0700000000000000050000000500000006000000616c7068617a0000";
const EDGES_HEX = "47475445010000000200000001000000020000006300000064000000";

const bytesOf = (hex: string) => Uint8Array.from(Buffer.from(hex, "hex"));
const hexOf = (bytes: Uint8Array) => Buffer.from(bytes).toString("hex");

const GRAPH = {
  nodeCount: 3,
  ids: Uint32Array.from([10, 20, 30]),
  positions: Float32Array.from([0, 1, 2.5, -3, 4, 5]),
  lodRank: Uint32Array.from([2, 0, 1]),
  radii: Float32Array.from([1, 2, 3]),
  colors: Uint8Array.from([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]),
  categories: Uint16Array.from([1, 2, 3]),
  labels: ["a", null, "héllo"],
  edgeCount: 2,
  edges: Uint32Array.from([0, 1, 1, 2]),
};

const TILE = {
  nodeCount: 3,
  ids: Uint32Array.from([7, 9, 11]),
  positions: Float32Array.from([1, 2, 3, 4, 5, 6]),
  lodRank: Uint32Array.from([0, 5, 6]),
  radii: Float32Array.from([1.5, 2.5, 3.5]),
  colors: Uint8Array.from([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]),
  categories: Uint16Array.from([3, 1, 2]),
  labels: ["alpha", null, "z"],
  edgeCount: 2,
  edgeOwner: Uint32Array.from([0, 2]),
  edgeOther: Uint32Array.from([42, 7]),
};

describe("binary format fixtures", () => {
  it("writes and reads the same .ggraph bytes as 0.1", () => {
    expect(hexOf(encodeGraph(GRAPH))).toBe(GRAPH_HEX);
    const graph = decodeGraph(bytesOf(GRAPH_HEX));
    expect([...graph.ids]).toEqual([10, 20, 30]);
    expect([...graph.positions]).toEqual([0, 1, 2.5, -3, 4, 5]);
    expect([...graph.lodRank]).toEqual([2, 0, 1]);
    expect([...(graph.radii ?? [])]).toEqual([1, 2, 3]);
    expect([...(graph.colors ?? [])]).toEqual([...GRAPH.colors]);
    expect([...(graph.categories ?? [])]).toEqual([1, 2, 3]);
    expect([0, 1, 2].map((index) => graph.labelAt?.(index))).toEqual(["a", null, "héllo"]);
    expect([...graph.edges]).toEqual([0, 1, 1, 2]);
  });

  it("writes and reads the same .ggtile bytes as 0.1", () => {
    expect(hexOf(encodeTile(TILE))).toBe(TILE_HEX);
    const tile = decodeTile(bytesOf(TILE_HEX));
    expect([...tile.ids]).toEqual([7, 9, 11]);
    expect([...tile.positions]).toEqual([1, 2, 3, 4, 5, 6]);
    expect([...tile.lodRank]).toEqual([0, 5, 6]);
    expect([...(tile.radii ?? [])]).toEqual([1.5, 2.5, 3.5]);
    expect([...(tile.colors ?? [])]).toEqual([...TILE.colors]);
    expect([...(tile.categories ?? [])]).toEqual([3, 1, 2]);
    expect([0, 1, 2].map((index) => tile.labelAt?.(index))).toEqual(["alpha", null, "z"]);
    expect([...tile.edgeOwner]).toEqual([0, 2]);
    expect([...tile.edgeOther]).toEqual([42, 7]);
  });

  it("writes and reads the same tile edge file bytes as 0.1", () => {
    const edges = { edgeCount: 2, edgeOwner: Uint32Array.from([1, 2]), edgeOther: Uint32Array.from([99, 100]) };
    expect(hexOf(encodeTileEdges(edges))).toBe(EDGES_HEX);
    const decoded = decodeTileEdges(bytesOf(EDGES_HEX), 3);
    expect([...decoded.edgeOwner]).toEqual([1, 2]);
    expect([...decoded.edgeOther]).toEqual([99, 100]);
  });

  it("decodes a fixture handed over at an odd byte offset", () => {
    const padded = new Uint8Array(bytesOf(GRAPH_HEX).length + 1);
    padded.set(bytesOf(GRAPH_HEX), 1);
    expect([...decodeGraph(padded.subarray(1)).ids]).toEqual([10, 20, 30]);
  });
});
