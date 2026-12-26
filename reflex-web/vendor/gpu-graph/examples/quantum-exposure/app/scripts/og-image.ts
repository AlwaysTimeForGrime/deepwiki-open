/**
 * Render the link-preview image, public/og.png (1200x630), from the running
 * app: the real map at its home view, with the question and the headline
 * count where the search panel would be.
 *
 *   npx vite --config examples/quantum-exposure/app/vite.config.ts &
 *   node --experimental-strip-types examples/quantum-exposure/app/scripts/og-image.ts [url]
 *
 * Uses the installed Chrome, as bench/run-browser-bench.ts does.
 */

import { join } from "node:path";
import { chromium } from "playwright";

const url = process.argv[2] ?? "http://127.0.0.1:21180/";
const out = join(import.meta.dirname, "..", "public", "og.png");

const browser = await chromium.launch({ channel: "chrome", headless: true, args: ["--use-angle=metal"] });
try {
  const page = await browser.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1 });
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(url, { waitUntil: "networkidle" });
  await page.waitForSelector("#graph canvas", { timeout: 20_000 });
  const meta = (await page.evaluate(() => fetch("/data/meta.json").then((response) => response.json()))) as {
    packages: number;
    byEcosystem: Record<string, { exposed: number }>;
  };
  const exposed = Object.values(meta.byEcosystem).reduce((sum, ecosystem) => sum + ecosystem.exposed, 0);
  await page.evaluate(
    ({ exposed, packages }) => {
      const panel = document.querySelector<HTMLElement>("#panel");
      if (!panel) throw new Error("no #panel");
      document.querySelector<HTMLElement>(".corner")?.remove();
      panel.innerHTML = `
        <div class="og">
          <p class="og-site">Quantum exposure map</p>
          <h1>Which open\u2011source packages depend on quantum\u2011breakable crypto?</h1>
          <p class="og-count"><strong>${exposed.toLocaleString("en-US")}</strong> of ${packages.toLocaleString("en-US")} npm and PyPI packages reach an RSA or elliptic-curve library</p>
          <p class="og-foot"><img src="/lodge-icon.svg" alt="" width="20" height="20" /> quantum.lodgelabs.ai</p>
        </div>`;
      const style = document.createElement("style");
      style.textContent = `
        #panel { gap: 0; justify-content: center; }
        .og { display: flex; flex-direction: column; height: 100%; }
        .og-site { margin: 0; color: var(--muted); font-size: 15px; font-weight: 500; }
        .og h1 { margin: 14px 0 0; font-size: 34px; line-height: 1.16; }
        .og-count { margin: 22px 0 0; color: var(--muted); font-size: 18px; line-height: 1.4; }
        .og-count strong { display: block; color: var(--paper); font-size: 44px; line-height: 1.1; font-weight: 600; }
        .og-foot { display: flex; align-items: center; gap: 10px; margin: auto 0 0; font-size: 16px; font-weight: 500; }
      `;
      document.head.append(style);
    },
    { exposed, packages: meta.packages },
  );
  // Let the tile windows stream in and the labels settle.
  await page.waitForTimeout(6_000);
  await page.screenshot({ path: out, type: "png" });
  if (errors.length > 0) throw new Error(`page errors: ${errors.join("; ")}`);
  console.error(`wrote ${out}`);
} finally {
  await browser.close();
}
