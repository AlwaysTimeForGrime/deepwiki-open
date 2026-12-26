/**
 * How the map draws a dependency edge.
 *
 * An edge between two exposed packages carries the exposure, so it takes the
 * color of its end farther from the crypto library, and is kept first when a
 * window has more edges than it may draw. Every other edge, most of them an
 * exposed package's ordinary dependencies such as lodash, takes the color of
 * packages with no path: colored as exposure, those edges washed the region
 * orange. All edges give the same light, so exposure is never drawn larger
 * than it is.
 *
 * Tiles do not keep an edge's direction, so this cannot say which end
 * depends on which. "Both ends exposed" needs no direction.
 */

import type { EdgeStyle, GraphWindow } from "../../../../src/index.ts";
import { BUCKET_COLORS, UNEXPOSED_BUCKET } from "../../pipeline/exposure.ts";

export const EDGE_ALPHA = 96;

const STYLES: EdgeStyle[] = BUCKET_COLORS.map(([r, g, b], bucket) => ({
  tier: bucket === UNEXPOSED_BUCKET ? 1 : 0,
  color: [r, g, b, EDGE_ALPHA] as const,
}));

export function exposureEdgeStyle(window: GraphWindow, a: number, b: number): EdgeStyle | null {
  const categories = window.categories;
  if (!categories) return null;
  return STYLES[Math.max(categories[a], categories[b])];
}
