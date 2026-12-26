import "./style.css";
import { GpuGraph, isWebglAvailable, type GpuGraphOverlay, type ViewportBounds } from "../../../../src/index.ts";
import { BUCKET_COLORS, BUCKET_LABELS, bucketOf, UNREACHED } from "../../pipeline/exposure.ts";
import {
  detail,
  loadHome,
  loadMeta,
  loadGraphSource,
  lookup,
  preloadSearch,
  suggest,
  type Detail,
  type Ecosystem,
  type Hit,
  type Meta,
} from "./data.ts";
import { exposureEdgeStyle } from "./edges.ts";
import { flyTo, viewForBounds } from "./flight.ts";
import { ecosystemLabel, packagePath, packageTitle, parsePackagePath, SPAM_REASON, spamTitle } from "./search-format.ts";
import { loadSeeds, type Seed } from "./seeds.ts";

const REPO = "https://github.com/lodge-data/gpu-graph";
const FULL_MAP = "https://quantum.lodgelabs.ai";
const LODGE_URL =
  "https://lodgelabs.ai/?utm_source=built_with_lodge&utm_medium=app_badge&utm_campaign=quantum-graph";

const $ = <T extends HTMLElement>(selector: string) => {
  const element = document.querySelector<T>(selector);
  if (!element) throw new Error(`Missing ${selector}`);
  return element;
};

const container = $<HTMLDivElement>("#graph");
const panel = $<HTMLElement>("#panel");
const form = $<HTMLFormElement>("#search");
const input = $<HTMLInputElement>("#search-input");
const list = $<HTMLUListElement>("#suggestions");
const result = $<HTMLElement>("#result");
const summary = $<HTMLElement>("#summary");
const legend = $<HTMLElement>("#legend");
const status = $<HTMLElement>("#status");

const phone = window.matchMedia("(max-width: 720px)").matches;
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

let graph: GpuGraph | null = null;
let meta: Meta | null = null;
let seeds = new Map<string, Seed>();
let home: ViewportBounds | null = null;

function plural(count: number, one: string, many: string): string {
  return `${count.toLocaleString("en-US")} ${count === 1 ? one : many}`;
}

function cssColor(bucket: number): string {
  const [r, g, b] = BUCKET_COLORS[bucket];
  return `rgb(${r} ${g} ${b})`;
}

function registryUrl(ecosystem: Ecosystem, name: string): string {
  return ecosystem === "npm"
    ? `https://www.npmjs.com/package/${name}`
    : `https://pypi.org/project/${encodeURIComponent(name)}/`;
}

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Partial<HTMLElementTagNameMap[K]> & { className?: string } = {},
  ...children: Array<Node | string | null>
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  Object.assign(node, props);
  for (const child of children) if (child !== null) node.append(child);
  return node;
}

/** Where shared links point: this page's own origin, or the public map when
 *  the page has none (inside a sandboxed frame its origin is "null"). */
function hasOwnOrigin(): boolean {
  return location.protocol === "http:" || location.protocol === "https:";
}

function siteOrigin(): string {
  return hasOwnOrigin() ? location.origin : FULL_MAP;
}

/** Record a page path in the address bar. A sandboxed frame has no address
 *  of its own and refuses, which only means there is nothing to update. */
function setPath(path: string): void {
  try {
    history.pushState(null, "", path);
  } catch {
    // No history to push in this frame.
  }
}

// --- legend and summary ----------------------------------------------------

function renderLegend(): void {
  legend.replaceChildren(
    ...BUCKET_LABELS.map((label, bucket) =>
      element(
        "li",
        {},
        element("span", { className: "swatch", style: `background:${cssColor(bucket)}` } as never),
        label,
      ),
    ),
  );
}

function renderSummary(data: Meta): void {
  const npm = data.byEcosystem.npm;
  const pypi = data.byEcosystem.PyPI;
  const exposed = npm.exposed + pypi.exposed;
  summary.textContent =
    `${exposed.toLocaleString("en-US")} of ${data.packages.toLocaleString("en-US")} npm and PyPI packages ` +
    `reach a library that implements RSA or elliptic-curve cryptography through their declared dependencies. ` +
    (data.subset
      ? `This smaller map draws the ${data.subset.drawnNodes.toLocaleString("en-US")} most depended-on packages and the paths ` +
        `from them. The full map of all ${data.drawnNodes.toLocaleString("en-US")} is at quantum.lodgelabs.ai.`
      : `The map draws the ${data.drawnNodes.toLocaleString("en-US")} packages that something depends on.`) +
    ` It leaves out ${data.leftOutAsSpam.toLocaleString("en-US")} npm packages that belong to spam rings.`;
  $("#snapshot").textContent = data.snapshot;
}

// --- graph -----------------------------------------------------------------

/** Screen pixels the panel covers on the left (desktop) or bottom (phone),
 *  so a framed view centers in the part of the canvas that is visible. */
function obstruction(): { left: number; bottom: number } {
  const rect = panel.getBoundingClientRect();
  if (phone) return { left: 0, bottom: Math.max(0, window.innerHeight - rect.top) };
  return { left: rect.right + 16, bottom: 0 };
}

function size() {
  return { width: container.clientWidth, height: container.clientHeight };
}

async function startGraph(): Promise<void> {
  if (!isWebglAvailable()) {
    status.textContent =
      "This browser cannot draw the map because WebGL 2 is off or missing. Search still works.";
    status.hidden = false;
    return;
  }
  const [source, homeBounds] = await Promise.all([loadGraphSource(phone ? 1 : 2.6), loadHome()]);
  home = homeBounds;
  const view = homeView(homeBounds);
  graph = new GpuGraph({
    container,
    source,
    maxNodes: phone ? 30_000 : 120_000,
    maxEdges: phone ? 30_000 : 160_000,
    edgeStyle: exposureEdgeStyle,
    glow: true,
    onWindow: phone ? undefined : drawEverything,
    onNodeClick: (node) => {
      if (node) void showNode(node.id, true);
    },
    onError: (error) => console.error(error),
  });
  graph.setView(view);
  // Development only (Vite drops this branch from builds): lets a capture
  // script put the camera at an exact view.
  if (import.meta.env.DEV) Object.assign(window, { quantumGraph: graph });
}

/** The first view draws the most important packages within a second or two.
 *  Then draw every package and edge in view, which is what the glow shows
 *  best and a few times the download. */
function drawEverything(): void {
  graph?.setBudget(1_000_000, 4_000_000);
}

/** The home bounds framed in the part of the canvas the panel leaves free. */
function homeView(bounds: ViewportBounds) {
  return viewForBounds(bounds, size(), obstruction(), 0.04);
}

function goHome(): void {
  if (!graph || !home) return;
  flyTo(graph, homeView(home), { reducedMotion });
}

// --- results ---------------------------------------------------------------

function overlayFor(path: Detail["path"], distance: number | null): GpuGraphOverlay {
  const points = path.map((step, index) => {
    const hops = distance === null ? UNREACHED : distance - index;
    const bucket = bucketOf(hops);
    return {
      x: step.x,
      y: step.y,
      radiusPx: index === 0 ? 10 : 7,
      color: BUCKET_COLORS[bucket],
      label: step.name,
    };
  });
  return {
    paths: path.length > 1 ? [{ points: path.map((step) => [step.x, step.y] as const), color: [236, 242, 254, 235], widthPx: 3 }] : [],
    points,
  };
}

function frame(path: Detail["path"]): void {
  if (!graph) return;
  const xs = path.map((step) => step.x);
  const ys = path.map((step) => step.y);
  const bounds = {
    minX: Math.min(...xs),
    minY: Math.min(...ys),
    maxX: Math.max(...xs),
    maxY: Math.max(...ys),
  };
  // A one-node path, or a path of near neighbours, still gets a neighbourhood.
  const minimum = 1400;
  const cx = (bounds.minX + bounds.maxX) / 2;
  const cy = (bounds.minY + bounds.maxY) / 2;
  const half = Math.max(minimum / 2, (bounds.maxX - bounds.minX) / 2, (bounds.maxY - bounds.minY) / 2);
  const view = viewForBounds(
    { minX: cx - half, minY: cy - half, maxX: cx + half, maxY: cy + half },
    size(),
    obstruction(),
    0.18,
  );
  flyTo(graph, view, { reducedMotion });
}

function verdict(name: string, distance: number | null, seedName: string | null, seedEcosystem: Ecosystem): HTMLElement {
  const seed = seedName ? seeds.get(`${seedEcosystem}:${seedName}`) : undefined;
  const code = (text: string) => element("code", {}, text);
  if (distance === 0) {
    return element(
      "p",
      { className: "verdict" },
      code(name),
      ` is one of the ${seeds.size} crypto libraries the map starts from. It implements ${seed?.primitives ?? "RSA or elliptic-curve cryptography"}.`,
    );
  }
  if (distance === null || !seedName) {
    return element(
      "p",
      { className: "verdict" },
      "No path from ",
      code(name),
      ` to any of the ${seeds.size} crypto libraries through its declared runtime dependencies. ` +
        (seedEcosystem === "npm"
          ? "It may still use RSA or elliptic curves through Node's built-in crypto module or the TLS stack, which no package graph can see."
          : "It may still use RSA or elliptic curves through an optional extra, Python's ssl module or OpenSSL, which this map does not count."),
    );
  }
  return element(
    "p",
    { className: "verdict" },
    code(name),
    ` is ${plural(distance, "dependency hop", "dependency hops")} from `,
    code(seedName),
    `, which implements ${seed?.primitives ?? "RSA or elliptic-curve cryptography"}.`,
  );
}

function chain(steps: Array<{ name: string; node: number | null; note?: string }>, distance: number | null): HTMLElement {
  return element(
    "ol",
    { className: "chain" },
    ...steps.map((step, index) => {
      const hops = distance === null ? UNREACHED : distance - index;
      const dot = element("span", { className: "dot", style: `background:${cssColor(bucketOf(hops))}` } as never);
      const label =
        step.node === null || index === 0
          ? element("span", { className: "step-name" }, step.name)
          : element("button", { type: "button", className: "step-name step-link" }, step.name);
      if (step.node !== null && index > 0) {
        const node = step.node;
        label.addEventListener("click", () => void showNode(node, true));
      }
      return element("li", {}, dot, label, step.note ? element("span", { className: "step-note" }, step.note) : null);
    }),
  );
}

function actions(ecosystem: Ecosystem, name: string): HTMLElement {
  if (!hasOwnOrigin()) {
    // A sandboxed frame can neither copy nor open links, so give the
    // address to copy by hand.
    const address = new URL(packagePath(ecosystem, name), FULL_MAP).toString();
    return element("p", { className: "caveat" }, "On the full map: ", element("code", {}, address));
  }
  const share = element("button", { type: "button", className: "action" }, "Share link");
  share.addEventListener("click", async () => {
    const url = new URL(packagePath(ecosystem, name), siteOrigin()).toString();
    try {
      if (navigator.share && phone) {
        await navigator.share({ title: `${name} on the quantum exposure map`, url });
      } else {
        await navigator.clipboard.writeText(url);
        share.textContent = "Link copied";
        setTimeout(() => (share.textContent = "Share link"), 1800);
      }
    } catch (error) {
      if ((error as DOMException).name !== "AbortError") {
        share.textContent = "Copy failed. Use the address bar.";
      }
    }
  });
  return element(
    "div",
    { className: "actions" },
    share,
    element("a", { className: "action", href: registryUrl(ecosystem, name), target: "_blank", rel: "noopener" }, `Open on ${ecosystemLabel(ecosystem)}`),
  );
}

/** Fill the result panel and the tab title, and draw ``overlay`` on the map
 *  (or clear it). */
function showResult(parts: Array<Node | null>, title: string, overlay: GpuGraphOverlay | null): void {
  result.replaceChildren(...parts.filter((part): part is Node => part !== null));
  result.hidden = false;
  panel.classList.add("has-result");
  graph?.setOverlay(overlay);
  document.title = title;
}

function showDetail(found: Detail, undrawn: Hit | null): void {
  const name = undrawn?.name ?? found.name;
  const ecosystem = undrawn?.ecosystem ?? found.ecosystem;
  const distance = undrawn ? undrawn.distance : found.distance;
  const steps: Array<{ name: string; node: number | null; note?: string }> = found.path.map((step) => ({
    name: step.name,
    node: step.node,
  }));
  if (undrawn) steps.unshift({ name: undrawn.name, node: null, note: "not drawn: nothing depends on it" });
  const seedName = distance !== null ? steps[steps.length - 1].name : null;
  const exposed = distance !== null;
  const facts = undrawn
    ? ecosystemLabel(ecosystem)
    : [
        ecosystemLabel(ecosystem),
        found.version,
        plural(found.dependents, "direct dependent", "direct dependents"),
        found.deprecated ? "deprecated" : null,
      ]
        .filter(Boolean)
        .join(", ");
  const parts = [
    element("h2", { className: "result-name" }, name),
    element("p", { className: "facts" }, facts),
    !undrawn && found.description ? element("p", { className: "description" }, found.description) : null,
    verdict(name, distance, seedName, ecosystem),
    exposed && steps.length > 1 ? chain(steps, distance) : null,
    exposed && distance !== 0
      ? element(
          "p",
          { className: "caveat" },
          "Exposure, not vulnerability. The path shows a dependency, not that this package calls RSA or elliptic-curve code.",
        )
      : null,
    actions(ecosystem, name),
  ];
  const overlay = overlayFor(found.path, undrawn ? (distance === null ? null : distance - 1) : found.distance);
  showResult(parts, packageTitle(name, distance), overlay);
  frame(found.path);
}

function showMissing(name: string, ecosystem?: Ecosystem): void {
  const where = ecosystem ? ecosystemLabel(ecosystem) : "npm or PyPI";
  showResult(
    [
      element("h2", { className: "result-name" }, name),
      element(
        "p",
        { className: "verdict" },
        meta?.subset
          ? `No ${where} package with this name is in this smaller map, which holds the ` +
              `${meta.subset.drawnNodes.toLocaleString("en-US")} most depended-on packages. ` +
              `Search all ${meta.packages.toLocaleString("en-US")} at quantum.lodgelabs.ai.`
          : `No ${where} package with this name is in the deps.dev snapshot of ${meta?.snapshot ?? "this map"}. Check the spelling, or search for its first letters.`,
      ),
    ],
    `${name}: not in the snapshot | Quantum exposure map`,
    null,
  );
}

let showToken = 0;

async function showNode(node: number, push: boolean): Promise<void> {
  if (!meta) return;
  const token = ++showToken;
  const found = await detail(node);
  if (token !== showToken) return;
  showDetail(found, null);
  if (push) setPath(packagePath(found.ecosystem, found.name));
}

async function showHit(hit: Hit, push: boolean): Promise<void> {
  if (!meta) return;
  const token = ++showToken;
  if (push) setPath(packagePath(hit.ecosystem, hit.name));
  if (hit.spam) {
    showResult(
      [
        element("h2", { className: "result-name" }, hit.name),
        element("p", { className: "facts" }, `${ecosystemLabel(hit.ecosystem)}, left out of the map as likely spam`),
        element("p", { className: "verdict" }, SPAM_REASON),
        element("p", { className: "caveat" }, "The downloadable dataset lists every package left out and the hub it depends on."),
        actions(hit.ecosystem, hit.name),
      ],
      spamTitle(hit.name),
      null,
    );
    return;
  }
  if (hit.target === null) {
    // Neither drawn nor exposed: nothing on the map to point at.
    showResult(
      [
        element("h2", { className: "result-name" }, hit.name),
        element("p", { className: "facts" }, `${ecosystemLabel(hit.ecosystem)}, not drawn: nothing depends on it`),
        verdict(hit.name, null, null, hit.ecosystem),
        actions(hit.ecosystem, hit.name),
      ],
      packageTitle(hit.name, null),
      null,
    );
    return;
  }
  const found = await detail(hit.target);
  if (token !== showToken) return;
  showDetail(found, hit.drawn ? null : hit);
}

// --- search box ----------------------------------------------------------

let suggestions: Hit[] = [];
let active = -1;
let suggestToken = 0;

function renderSuggestions(): void {
  list.replaceChildren(
    ...suggestions.map((hit, index) => {
      const hops = hit.spam
        ? "left out as spam"
        : hit.distance === null
          ? "no path"
          : hit.distance === 0
            ? "crypto library"
            : plural(hit.distance, "hop", "hops");
      const item = element(
        "li",
        { id: `suggestion-${index}`, className: index === active ? "active" : "" },
        element("span", { className: "dot", style: `background:${cssColor(bucketOf(hit.distance ?? UNREACHED))}` } as never),
        element("span", { className: "suggestion-name" }, hit.name),
        element("span", { className: "suggestion-meta" }, `${ecosystemLabel(hit.ecosystem)}, ${hops}`),
      );
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", String(index === active));
      item.addEventListener("pointerdown", (event) => {
        event.preventDefault();
        choose(hit);
      });
      return item;
    }),
  );
  const open = suggestions.length > 0;
  list.hidden = !open;
  input.setAttribute("aria-expanded", String(open));
  input.setAttribute("aria-activedescendant", active >= 0 ? `suggestion-${active}` : "");
}

function choose(hit: Hit): void {
  input.value = hit.name;
  suggestions = [];
  active = -1;
  renderSuggestions();
  input.blur();
  void showHit(hit, true);
}

input.addEventListener("focus", preloadSearch, { once: true });
input.addEventListener("input", async () => {
  const token = ++suggestToken;
  const query = input.value;
  try {
    const hits = await suggest(query);
    if (token !== suggestToken) return;
    suggestions = hits;
    active = -1;
    renderSuggestions();
  } catch (error) {
    console.error(error);
  }
});
input.addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown" && suggestions.length > 0) {
    active = (active + 1) % suggestions.length;
    renderSuggestions();
    event.preventDefault();
  } else if (event.key === "ArrowUp" && suggestions.length > 0) {
    active = (active - 1 + suggestions.length) % suggestions.length;
    renderSuggestions();
    event.preventDefault();
  } else if (event.key === "Escape") {
    suggestions = [];
    active = -1;
    renderSuggestions();
  }
});
input.addEventListener("blur", () => {
  setTimeout(() => {
    suggestions = [];
    renderSuggestions();
  }, 120);
});
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (active >= 0 && suggestions[active]) return choose(suggestions[active]);
  const query = input.value.trim();
  if (!query) return;
  const exact = await lookup(query);
  if (exact.length > 0) return choose(exact[0]);
  if (suggestions[0]) return choose(suggestions[0]);
  showMissing(query);
});

$("#home").addEventListener("click", () => {
  graph?.setOverlay(null);
  result.hidden = true;
  panel.classList.remove("has-result");
  input.value = "";
  setPath("/");
  document.title = "Quantum exposure map of npm and PyPI | Lodge";
  goHome();
});

// --- routing -----------------------------------------------------------

function route(): { ecosystem: Ecosystem; name: string } | null {
  return parsePackagePath(location.pathname);
}

/** Show the package the address names. ``hits`` is its lookup when the
 *  caller already started one. */
async function openRoute(push: boolean, hits?: Promise<Hit[]>): Promise<void> {
  const target = route();
  if (!target) return;
  input.value = target.name;
  const found = await (hits ?? lookup(target.name, target.ecosystem));
  if (found.length === 0) return showMissing(target.name, target.ecosystem);
  await showHit(found[0], push);
}

window.addEventListener("popstate", () => {
  if (route()) void openRoute(false);
  else $("#home").click();
});

// --- GitHub stars ------------------------------------------------------

async function showStars(): Promise<void> {
  try {
    const response = await fetch("https://api.github.com/repos/lodge-data/gpu-graph", {
      headers: { Accept: "application/vnd.github+json" },
    });
    if (!response.ok) return;
    const repo = (await response.json()) as { stargazers_count?: number };
    if (typeof repo.stargazers_count === "number" && repo.stargazers_count > 0) {
      const count = document.querySelector<HTMLElement>("#stars");
      if (!count) return;
      count.textContent = repo.stargazers_count.toLocaleString("en-US");
      count.hidden = false;
    }
  } catch {
    // The button works without a count.
  }
}

// --- start -------------------------------------------------------------

async function start(): Promise<void> {
  // The corner links are absent where links cannot open, as in the Lodge app.
  const star = document.querySelector<HTMLAnchorElement>("#star");
  const lodge = document.querySelector<HTMLAnchorElement>("#lodge");
  if (star) star.href = REPO;
  if (lodge) lodge.href = LODGE_URL;
  renderLegend();
  // The graph, the counts and a linked package's lookup need nothing from
  // one another, so they load together.
  const graphReady = startGraph().catch((error: unknown) => {
    console.error(error);
    status.textContent = "The map could not load. Search still works.";
    status.hidden = false;
  });
  const target = route();
  const hits = target ? lookup(target.name, target.ecosystem) : undefined;
  const [loadedMeta, loadedSeeds] = await Promise.all([loadMeta(), loadSeeds()]);
  meta = loadedMeta;
  seeds = loadedSeeds;
  renderSummary(meta);
  // A package's path is drawn on the map, so it waits for the graph.
  await graphReady;
  if (target) await openRoute(false, hits);
  if (star) void showStars();
}

start().catch((error: unknown) => {
  console.error(error);
  status.textContent = "Something failed to load. Reload the page to try again.";
  status.hidden = false;
});
