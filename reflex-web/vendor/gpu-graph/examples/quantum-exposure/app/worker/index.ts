/**
 * The Cloudflare Worker in front of the static site.
 *
 * Every file is a static asset. The Worker only runs first for the home page
 * and package pages (/npm/<name>, /pypi/<name>, see wrangler.jsonc), and
 * rewrites the page's title and link-preview tags so a shared link says what
 * the map says about that package. Everything it reads is a static asset of
 * the same deployment, through the ASSETS binding: no network calls.
 */

import {
  ecosystemLabel,
  matchName,
  packagePath,
  packageTitle,
  parsePackagePath,
  parseShard,
  SPAM_REASON,
  shardOf,
  spamTitle,
  type Hit,
} from "../src/search-format.ts";

interface Env {
  ASSETS: { fetch(input: Request | string): Promise<Response> };
}

interface Preview {
  title: string;
  description: string;
  url: string;
}

const SITE_TITLE = "Quantum exposure map of npm and PyPI | Lodge";
const SITE_DESCRIPTION_TAIL = "colored by dependency hops to an RSA or elliptic-curve library. Search any package.";

let startsPromise: Promise<string[]> | null = null;
let descriptionPromise: Promise<string> | null = null;

async function asset(env: Env, origin: string, path: string): Promise<Response> {
  const response = await env.ASSETS.fetch(new Request(new URL(path, origin)));
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
  return response;
}

/** The shard starts, parsed once per isolate. */
function shardStarts(env: Env, origin: string): Promise<string[]> {
  if (!startsPromise) {
    startsPromise = asset(env, origin, "/data/search/index.json")
      .then((response) => response.json() as Promise<{ starts: string[] }>)
      .then((index) => index.starts);
    startsPromise.catch(() => {
      startsPromise = null;
    });
  }
  return startsPromise;
}

/** The home page's description, with the drawn count from meta.json. */
function siteDescription(env: Env, origin: string): Promise<string> {
  if (!descriptionPromise) {
    descriptionPromise = asset(env, origin, "/data/meta.json")
      .then((response) => response.json() as Promise<{ drawnNodes: number }>)
      .then((meta) => `${meta.drawnNodes.toLocaleString("en-US")} npm and PyPI packages, ${SITE_DESCRIPTION_TAIL}`);
    descriptionPromise.catch(() => {
      descriptionPromise = null;
    });
  }
  return descriptionPromise.catch((error: unknown) => {
    console.error("meta.json failed", error);
    return `npm and PyPI packages, ${SITE_DESCRIPTION_TAIL}`;
  });
}

async function findPackage(env: Env, origin: string, ecosystem: Hit["ecosystem"], name: string): Promise<Hit | null> {
  const starts = await shardStarts(env, origin);
  const shard = shardOf(starts, name.toLowerCase());
  const text = await (await asset(env, origin, `/data/search/s/${shard}.txt`)).text();
  return matchName(parseShard(text), name, ecosystem)[0] ?? null;
}

function hops(count: number): string {
  return `${count} dependency ${count === 1 ? "hop" : "hops"}`;
}

function packagePreview(hit: Hit, origin: string): Preview {
  const registry = ecosystemLabel(hit.ecosystem);
  const url = new URL(packagePath(hit.ecosystem, hit.name), origin).toString();
  if (hit.spam) {
    return { title: spamTitle(hit.name), description: SPAM_REASON, url };
  }
  if (hit.distance === 0) {
    return {
      title: packageTitle(hit.name, 0),
      description: `${hit.name} (${registry}) is one of the libraries that implement RSA or elliptic-curve cryptography. See every npm and PyPI package that depends on it.`,
      url,
    };
  }
  if (hit.distance === null) {
    return {
      title: packageTitle(hit.name, null),
      description: `No declared dependency path from ${hit.name} (${registry}) to a library that implements RSA or elliptic-curve cryptography. Search any npm or PyPI package.`,
      url,
    };
  }
  return {
    title: packageTitle(hit.name, hit.distance),
    description: `${hit.name} (${registry}) is ${hops(hit.distance)} from a library that implements RSA or elliptic-curve cryptography, which a large quantum computer would break. See the path.`,
    url,
  };
}

function rewrite(page: Response, preview: Preview, origin: string): Response {
  const setContent = (content: string) => ({
    element(element: { setAttribute(name: string, value: string): void }) {
      element.setAttribute("content", content);
    },
  });
  const rewritten = new HTMLRewriter()
    .on("title", {
      element(element: { setInnerContent(content: string): void }) {
        element.setInnerContent(preview.title);
      },
    })
    .on('meta[name="description"]', setContent(preview.description))
    .on('meta[property="og:title"]', setContent(preview.title))
    .on('meta[property="og:description"]', setContent(preview.description))
    .on('meta[property="og:url"]', setContent(preview.url))
    .on('meta[property="og:image"]', setContent(new URL("/og.png", origin).toString()))
    .on('link[rel="canonical"]', {
      element(element: { setAttribute(name: string, value: string): void }) {
        element.setAttribute("href", preview.url);
      },
    })
    .transform(page);
  const headers = new Headers(rewritten.headers);
  // The page differs per package, so it must not be cached as the one
  // index.html it was rewritten from.
  headers.set("Cache-Control", "public, max-age=300");
  headers.delete("ETag");
  return new Response(rewritten.body, { status: 200, headers });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const target = parsePackagePath(url.pathname);
    // The Worker also runs for paths with no asset. Those get the assets'
    // own 404, not the app.
    if ((request.method !== "GET" && request.method !== "HEAD") || (!target && url.pathname !== "/")) {
      return env.ASSETS.fetch(request);
    }
    const lookup = target
      ? findPackage(env, url.origin, target.ecosystem, target.name).catch((error: unknown) => {
          console.error("package preview failed", error);
          return null;
        })
      : Promise.resolve(null);
    const [page, description, hit] = await Promise.all([
      asset(env, url.origin, "/index.html"),
      siteDescription(env, url.origin),
      lookup,
    ]);
    const home: Preview = { title: SITE_TITLE, description, url: new URL("/", url.origin).toString() };
    // An unknown name still gets the app, which says it is not in the
    // snapshot, with the site's own preview.
    return rewrite(page, hit ? packagePreview(hit, url.origin) : home, url.origin);
  },
};
