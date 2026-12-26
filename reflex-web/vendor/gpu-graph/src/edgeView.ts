/**
 * Which of a window's edges to draw for the view on screen.
 *
 * A window covers more than the screen: the streamer asks for a box about
 * twice the viewport, so a pan hits its cache instead of the network. Drawing
 * its edges as they come goes wrong in two ways. Most of them are off screen,
 * or cross the screen between two nodes that are not on it, so the lines in
 * view say nothing about the nodes in view. And the amount of line on screen
 * swings with zoom: a few thousand edges vanish at an overview, the same
 * window zoomed in is a solid wash.
 *
 * So for each view this keeps the edges with an end on screen (or just off
 * it), lowest tier first and shortest first, and stops once the lines would
 * cover a set share of the canvas. A view a little over that share is dimmed
 * rather than cut, so edges fade as the view fills before any are dropped.
 * In a crowded view long lines are faded by their length: they show which
 * way an edge goes without burying the short lines between the nodes in view.
 * A sparse view, such as a close zoom where every line runs to a package far
 * off screen, has ink to spare, and its lines keep their full color.
 */

import { boundsContain, type ViewportBounds } from "./bounds.ts";
import { gatherEdges, type WindowScene } from "./scene.ts";

/** How far past each side of the view an edge's end may be, as a share of the
 *  view's width or height, and still count as on screen. The renderer
 *  chooses edges again before a pan reaches it (``EDGE_VIEW_PAN_SHARE``). */
export const EDGE_VIEW_MARGIN = 0.25;

/** Default share of the canvas the drawn edge lines may cover. */
export const DEFAULT_EDGE_INK = 0.22;

/** Default lowest opacity edges are dimmed to before any are cut. */
export const DEFAULT_EDGE_MIN_OPACITY = 0.45;

/** Edges are ranked within a tier by on-screen length in doubling classes
 *  from this many pixels, shortest first. */
const SHORT_EDGE_PX = 16;
const LENGTH_CLASSES = 12;
const KEY_COUNT = 256 * LENGTH_CLASSES;

/** Lines longer than this on screen are faded in proportion, down to
 *  ``MIN_LONG_EDGE_FADE``: a line to a node far off screen still shows which
 *  way it goes, without drowning the short lines between nodes in view. The
 *  fade only goes as deep as the ink budget needs: a view whose lines fit the
 *  budget unfaded draws them unfaded. */
export const LONG_EDGE_PX = 240;
const MIN_LONG_EDGE_FADE = 0.2;

export interface EdgeViewOptions {
  /** The view on screen, in layout units. */
  view: ViewportBounds;
  /** Screen pixels per layout unit. */
  pixelsPerUnit: number;
  /** Share of the canvas the drawn lines may cover, counting a pixel once per
   *  line that crosses it. ``null`` draws every edge with an end in view. */
  ink: number | null;
  /** Most edges drawn. */
  limit: number;
  /** Lowest opacity a dense view is dimmed to before edges are cut. */
  minOpacity?: number;
  /** The last choice for the same scene. When the same edges are chosen at
   *  the same scale, its arrays are reused, so only the opacity changes. */
  previous?: EdgeView | null;
}

export interface EdgeView {
  /** The scene with only the drawn edges, in draw order. Node arrays are the
   *  input scene's own. */
  scene: WindowScene;
  /** Opacity for the edge layer. */
  opacity: number;
  /** The scene this was chosen from, the drawn edges' indices in it, in draw
   *  order, the scale and the fade floor: what ``previous`` is matched on. */
  source: WindowScene;
  edges: Uint32Array;
  pixelsPerUnit: number;
  /** The least fade long lines were given, baked into the edge colors. */
  fadeFloor: number;
}

/** The share, 0 to 1, of segment ``(x0, y0)-(x1, y1)`` inside ``box``
 *  (Liang-Barsky). Written out with no arrays or closures: it runs for every
 *  edge a view takes. */
function clippedFraction(x0: number, y0: number, x1: number, y1: number, box: ViewportBounds): number {
  const dx = x1 - x0;
  const dy = y1 - y0;
  let enter = 0;
  let leave = 1;
  let t: number;
  if (dx === 0) {
    if (x0 < box.minX || x0 > box.maxX) return 0;
  } else {
    const a = (box.minX - x0) / dx;
    const b = (box.maxX - x0) / dx;
    t = Math.min(a, b);
    if (t > enter) enter = t;
    t = Math.max(a, b);
    if (t < leave) leave = t;
  }
  if (dy === 0) {
    if (y0 < box.minY || y0 > box.maxY) return 0;
  } else {
    const a = (box.minY - y0) / dy;
    const b = (box.maxY - y0) / dy;
    t = Math.min(a, b);
    if (t > enter) enter = t;
    t = Math.max(a, b);
    if (t < leave) leave = t;
  }
  return enter < leave ? leave - enter : 0;
}

/** Length of the part of segment ``(x0, y0)-(x1, y1)`` inside ``box``. */
export function clippedLength(x0: number, y0: number, x1: number, y1: number, box: ViewportBounds): number {
  return clippedFraction(x0, y0, x1, y1, box) * Math.hypot(x1 - x0, y1 - y0);
}

/** Scratch buffers, grown as needed and reused: choosing edges runs on every
 *  window and camera step, and would otherwise allocate a few megabytes of
 *  short-lived arrays each time. The function is synchronous, so one set is
 *  enough. */
let nearScratch = new Uint32Array(0);
let keyScratch = new Uint16Array(0);
let orderScratch = new Uint32Array(0);
/** Per edge, by its index in the scene: length on screen, and the ink of its
 *  part in view before any fade. */
let lengthScratch = new Float32Array(0);
let inkScratch = new Float32Array(0);
const counts = new Uint32Array(KEY_COUNT + 1);

function ensureScratch(size: number): void {
  if (nearScratch.length >= size) return;
  const grown = Math.max(size, nearScratch.length * 2);
  nearScratch = new Uint32Array(grown);
  keyScratch = new Uint16Array(grown);
  orderScratch = new Uint32Array(grown);
  lengthScratch = new Float32Array(grown);
  inkScratch = new Float32Array(grown);
}

const FADE_FLOOR_STEPS = 16;

/** The least fade for a share of ink to spare, in steps of 1/16, from
 *  ``MIN_LONG_EDGE_FADE`` to 1. */
function steppedFloor(share: number): number {
  if (share >= 1) return 1;
  return Math.max(MIN_LONG_EDGE_FADE, Math.floor(share * FADE_FLOOR_STEPS) / FADE_FLOOR_STEPS);
}

/** A line's fade by its length on screen, never below ``floor``. */
function fadeFor(lengthPx: number, floor: number): number {
  return Math.max(floor, Math.min(1, LONG_EDGE_PX / lengthPx));
}

function sameEdges(previous: EdgeView, order: Uint32Array, drawn: number): boolean {
  if (previous.edges.length !== drawn) return false;
  for (let index = 0; index < drawn; index += 1) {
    if (previous.edges[index] !== order[index]) return false;
  }
  return true;
}

/** Choose and order the edges to draw for ``options.view``. */
export function selectViewEdges(scene: WindowScene, options: EdgeViewOptions): EdgeView {
  const { view, pixelsPerUnit } = options;
  const minOpacity = options.minOpacity ?? DEFAULT_EDGE_MIN_OPACITY;
  const padX = (view.maxX - view.minX) * EDGE_VIEW_MARGIN;
  const padY = (view.maxY - view.minY) * EDGE_VIEW_MARGIN;
  const near: ViewportBounds = {
    minX: view.minX - padX,
    minY: view.minY - padY,
    maxX: view.maxX + padX,
    maxY: view.maxY + padY,
  };
  const source = scene.edgeSourcePositions;
  const target = scene.edgeTargetPositions;
  ensureScratch(scene.edgeWidths.length);
  const budgeted = options.ink !== null;

  // The edges with an end near the view, each keyed by tier, then by length
  // class on screen, shortest first. A line across the whole screen costs as
  // much ink as dozens of short ones and says less about the nodes around it,
  // so it comes last in its tier.
  counts.fill(0);
  let candidates = 0;
  let unfadedInk = 0;
  for (let edge = 0; edge < scene.edgeWidths.length; edge += 1) {
    const s = edge * 3;
    if (!boundsContain(near, source[s], source[s + 1]) && !boundsContain(near, target[s], target[s + 1])) continue;
    const lengthPx = Math.hypot(target[s] - source[s], target[s + 1] - source[s + 1]) * pixelsPerUnit;
    // Ink only counts against a budget: without one, skip the clipping.
    const ink = budgeted
      ? clippedFraction(source[s], source[s + 1], target[s], target[s + 1], view) * lengthPx * scene.edgeWidths[edge]
      : 0;
    lengthScratch[edge] = lengthPx;
    inkScratch[edge] = ink;
    unfadedInk += ink;
    const lengthClass = Math.min(LENGTH_CLASSES - 1, Math.floor(Math.log2(1 + lengthPx / SHORT_EDGE_PX)));
    const key = scene.edgeTiers[edge] * LENGTH_CLASSES + lengthClass;
    nearScratch[candidates] = edge;
    keyScratch[candidates] = key;
    candidates += 1;
    counts[key + 1] += 1;
  }
  // Stable counting sort: within a key, window order stands, and sources
  // send the most important edges first.
  for (let key = 0; key < KEY_COUNT; key += 1) counts[key + 1] += counts[key];
  for (let index = 0; index < candidates; index += 1) {
    orderScratch[counts[keyScratch[index]]++] = nearScratch[index];
  }

  // Take edges in order until the lines would cover ``ink`` of the canvas,
  // dimmed, at the lowest opacity.
  const canvasPixels =
    (view.maxX - view.minX) * (view.maxY - view.minY) * pixelsPerUnit * pixelsPerUnit;
  const inkTarget = options.ink === null ? Infinity : options.ink * canvasPixels;
  const ceiling = inkTarget / minOpacity;
  // Long lines fade only as far as the budget needs: not at all when every
  // candidate fits unfaded, in full when they would take five times the ink.
  // Without a budget they always fade in full. Stepped, so a small camera
  // move that keeps the same edges can reuse the previous choice.
  const fadeFloor = budgeted ? steppedFloor(inkTarget / Math.max(unfadedInk, 1e-9)) : MIN_LONG_EDGE_FADE;
  const limit = Math.max(0, Math.min(Math.floor(options.limit), candidates));
  let drawn = 0;
  let covered = 0;
  for (; drawn < limit; drawn += 1) {
    const edge = orderScratch[drawn];
    const pixels = inkScratch[edge] * fadeFor(lengthScratch[edge], fadeFloor);
    if (covered + pixels > ceiling) break;
    covered += pixels;
  }
  const opacity = covered > inkTarget ? Math.max(minOpacity, inkTarget / covered) : 1;

  const previous = options.previous;
  if (
    previous &&
    previous.source === scene &&
    previous.pixelsPerUnit === pixelsPerUnit &&
    previous.fadeFloor === fadeFloor &&
    sameEdges(previous, orderScratch, drawn)
  ) {
    return { ...previous, opacity };
  }

  const edges = orderScratch.slice(0, drawn);
  const gathered = gatherEdges(scene, edges);
  const edgeTiers = new Uint8Array(drawn);
  for (let index = 0; index < drawn; index += 1) {
    const edge = edges[index];
    gathered.edgeColors[index * 4 + 3] = scene.edgeColors[edge * 4 + 3] * fadeFor(lengthScratch[edge], fadeFloor);
    edgeTiers[index] = scene.edgeTiers[edge];
  }
  return {
    scene: { ...scene, ...gathered, edgeTiers },
    opacity,
    source: scene,
    edges,
    pixelsPerUnit,
    fadeFloor,
  };
}
