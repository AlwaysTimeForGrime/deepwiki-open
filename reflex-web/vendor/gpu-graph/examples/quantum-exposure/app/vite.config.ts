import { createHash } from "node:crypto";
import { createReadStream, existsSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { extname, join, resolve, sep } from "node:path";
import { defineConfig, type Plugin } from "vite";

const here = import.meta.dirname;

// The generated data (tiles, search shards, details) is about 300 MB and
// lives outside git. Point QUANTUM_SITE_DIR at the directory that holds
// data/, as written by pipeline/tiles.ts and pipeline/app_data.py.
const siteDir = resolve(process.env.QUANTUM_SITE_DIR ?? join(homedir(), "lodge-oss", "quantum-graph-data", "site"));

/** A hash of every data file's name and bytes, which takes about a second. */
function dataVersion(): string {
  const dir = join(siteDir, "data");
  const hash = createHash("sha256");
  const files = existsSync(dir) ? readdirSync(dir, { recursive: true, encoding: "utf8" }).sort() : [];
  for (const name of files) {
    const path = join(dir, name);
    if (statSync(path).isFile()) hash.update(name).update(readFileSync(path));
  }
  return hash.digest("hex").slice(0, 12);
}

// Read by index.html and src/data.ts, which add it to every data URL.
process.env.VITE_DATA_VERSION = dataVersion();

const TYPES: Record<string, string> = {
  ".json": "application/json",
  // Search shards are tab-separated but named .txt: Cloudflare compresses
  // text/plain and not text/tab-separated-values.
  ".txt": "text/plain; charset=utf-8",
  // Tiles are gzip files the browser inflates itself, so they must arrive
  // as plain bytes with no Content-Encoding.
  ".gz": "application/octet-stream",
};

/** Serve /data/* from the site directory during development, and build the
 *  app shell into that same directory, next to data/, so the deployable site
 *  is one directory and the data is never copied. */
function siteData(): Plugin {
  return {
    name: "quantum-site-data",
    buildStart() {
      // The shell's previous build: hashed bundles and the page. data/ stays.
      rmSync(join(siteDir, "assets"), { recursive: true, force: true });
    },
    configureServer(server) {
      server.middlewares.use("/data", (request, response, next) => {
        let path: string;
        try {
          path = decodeURIComponent((request.url ?? "/").split("?")[0]);
        } catch {
          // A malformed percent escape names no file.
          response.statusCode = 400;
          response.end();
          return;
        }
        const file = resolve(siteDir, "data", `.${path}`);
        if (!file.startsWith(resolve(siteDir, "data") + sep)) {
          response.statusCode = 403;
          response.end();
          return;
        }
        let size: number;
        try {
          const stat = statSync(file);
          if (!stat.isFile()) return next();
          size = stat.size;
        } catch {
          response.statusCode = 404;
          response.end();
          return;
        }
        response.setHeader("Content-Type", TYPES[extname(file)] ?? "application/octet-stream");
        response.setHeader("Content-Length", String(size));
        createReadStream(file).pipe(response);
      });
    },
  };
}

const localServer = {
  host: "127.0.0.1",
  port: Number(process.env.QUANTUM_APP_PORT ?? 21180),
  strictPort: true,
};

export default defineConfig({
  root: here,
  appType: "spa",
  plugins: [siteData()],
  server: localServer,
  preview: localServer,
  build: {
    outDir: siteDir,
    emptyOutDir: false,
    target: "es2022",
    // deck.gl is most of the bundle, about 220 KB gzipped, and the map needs
    // all of it before the first frame, so splitting would not help.
    chunkSizeWarningLimit: 1000,
  },
});
