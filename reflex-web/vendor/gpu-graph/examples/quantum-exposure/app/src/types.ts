/**
 * The shapes of the viewer's data files, shared by the streamed build
 * (data.ts) and the Lodge app build (exapp/data.ts).
 */

import type { Ecosystem } from "./search-format.ts";

/** meta.json, written by pipeline/app_data.py. */
export interface Meta {
  snapshot: string;
  packages: number;
  dependencyEdges: number;
  drawnNodes: number;
  drawnEdges: number;
  byEcosystem: Record<"npm" | "PyPI", { packages: number; exposed: number; drawn: number }>;
  /** Drawn packages per details/<k>.json file. */
  detailBlock: number;
  leftOutAsSpam: number;
  /** Set when this build carries only part of the drawn graph, as the Lodge
   *  app does. */
  subset?: { drawnNodes: number };
}

/** seeds.json: the crypto libraries the exposure is measured from. */
export interface SeedFile {
  seeds: Array<{ system: "NPM" | "PYPI"; name: string; primitives: string; reason: string }>;
}

export interface PathStep {
  node: number;
  name: string;
  x: number;
  y: number;
}

export interface Detail {
  node: number;
  name: string;
  ecosystem: Ecosystem;
  version: string;
  distance: number | null;
  dependents: number;
  deprecated: boolean;
  description: string;
  /** From the package to its nearest seed, inclusive. Just the package when
   *  it is not exposed. */
  path: PathStep[];
}

/** One drawn package in details/<k>.json: name, ecosystem (n|p), version,
 *  distance, dependents, deprecated, description, and the path as
 *  [node, name, x, y] steps. */
export type RawDetail = [
  string,
  "n" | "p",
  string,
  number | null,
  number,
  boolean,
  string,
  Array<[number, string, number, number]>,
];
