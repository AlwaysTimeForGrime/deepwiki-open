/**
 * Exposure buckets, shared by the layout step and the viewer so a color means
 * the same thing in the file and on screen.
 *
 *   0  a seed: implements RSA or elliptic-curve public-key crypto
 *   1  depends on a seed directly
 *   2  two hops away
 *   3  three hops away
 *   4  four or more hops away
 *   5  reaches no seed through declared runtime dependencies
 */

export const UNREACHED = 255;
export const BUCKET_COUNT = 6;
export const UNEXPOSED_BUCKET = 5;

export const BUCKET_LABELS = [
  "Crypto library (seed)",
  "1 hop",
  "2 hops",
  "3 hops",
  "4+ hops",
  "No path found",
] as const;

// Warm ramp from the seed outwards, neutral slate for the unexposed.
export const BUCKET_COLORS: ReadonlyArray<readonly [number, number, number, number]> = [
  [255, 59, 48, 255],
  [255, 122, 41, 255],
  [255, 176, 46, 255],
  [240, 214, 92, 255],
  [196, 190, 140, 255],
  [62, 108, 255, 255],
];

export function bucketOf(distance: number): number {
  if (distance === UNREACHED) return UNEXPOSED_BUCKET;
  return Math.min(distance, 4);
}
