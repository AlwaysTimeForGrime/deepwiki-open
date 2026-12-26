/**
 * The search files' format, shared by the browser and the Worker that writes
 * per-package link previews. See pipeline/app_data.py for the writer.
 *
 * search/index.json holds the first lowercased name of each shard. A shard
 * line is
 *
 *   name  ecosystem(n|p)  distance(or empty)  drawn(1|0)  target  dependents  spam(s|empty)
 */

export type Ecosystem = "npm" | "pypi";

/** One search result. ``target`` is the drawn node to show for it. */
export interface Hit {
  name: string;
  ecosystem: Ecosystem;
  distance: number | null;
  drawn: boolean;
  target: number | null;
  dependents: number;
  /** Left out of the map as an npm spam hub or a dependent of one. */
  spam: boolean;
}

/** The ecosystem of a data file's one-letter code. */
export function ecosystemOf(code: "n" | "p"): Ecosystem {
  return code === "n" ? "npm" : "pypi";
}

/** How the registry writes its own name. */
export function ecosystemLabel(ecosystem: Ecosystem): string {
  return ecosystem === "npm" ? "npm" : "PyPI";
}

export function parseLine(line: string): Hit | null {
  const [name, eco, distance, drawn, target, dependents, spam] = line.split("\t");
  if (!name || (eco !== "n" && eco !== "p")) return null;
  return {
    name,
    ecosystem: ecosystemOf(eco),
    distance: distance === "" ? null : Number(distance),
    drawn: drawn === "1",
    target: target === "" ? null : Number(target),
    dependents: Number(dependents),
    spam: spam === "s",
  };
}

export function parseShard(text: string): Hit[] {
  return text.split("\n").map(parseLine).filter((hit): hit is Hit => hit !== null);
}

/** The shard a lowercase key falls in: the last one starting at or before
 *  it. Names are never split across shards, so one shard holds every
 *  package with that lowercased name. */
export function shardOf(starts: readonly string[], key: string): number {
  let lo = 0;
  let hi = starts.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (starts[mid] <= key) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

/** The packages in ``hits`` named ``name`` case-insensitively, in
 *  ``ecosystem`` when given, exact case first, then most depended on. */
export function matchName(hits: readonly Hit[], name: string, ecosystem?: Ecosystem): Hit[] {
  const key = name.toLowerCase();
  return hits
    .filter((hit) => hit.name.toLowerCase() === key && (!ecosystem || hit.ecosystem === ecosystem))
    .sort((a, b) => Number(b.name === name) - Number(a.name === name) || b.dependents - a.dependents);
}

/** The path of a package's page, ``/npm/@scope/name`` or ``/pypi/name``.
 *  A scope's ``@`` stays as it is, the way npm writes it. */
export function packagePath(ecosystem: Ecosystem, name: string): string {
  const segments = name.split("/").map((segment) => encodeURIComponent(segment).replace(/^%40/, "@"));
  return `/${ecosystem}/${segments.join("/")}`;
}

/** The package a page path names, or null for any other path. */
export function parsePackagePath(pathname: string): { ecosystem: Ecosystem; name: string } | null {
  const match = /^\/(npm|pypi)\/(.+)$/.exec(pathname);
  if (!match) return null;
  try {
    const name = match[2].split("/").map(decodeURIComponent).join("/");
    return name ? { ecosystem: match[1] as Ecosystem, name } : null;
  } catch {
    // A malformed percent escape names no package.
    return null;
  }
}

/** A package page's title, the same in the browser and in link previews. */
export function packageTitle(name: string, distance: number | null): string {
  const claim =
    distance === null
      ? `${name}: no path to quantum-breakable crypto`
      : distance === 0
        ? `${name} implements quantum-breakable crypto`
        : `${name}: ${distance} dependency ${distance === 1 ? "hop" : "hops"} from quantum-breakable crypto`;
  return `${claim} | Quantum exposure map`;
}

/** The title of a package left out as spam. */
export function spamTitle(name: string): string {
  return `${name}: left out as likely npm spam | Quantum exposure map`;
}

/** Why spam is left out, in the panel and in link previews. */
export const SPAM_REASON =
  "Thousands of npm packages are published to farm rewards, and each depends on the same few hub packages so the hubs " +
  "look widely used. This package is one of those hubs or depends on one, so the map leaves it out.";
