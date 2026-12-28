// Verify the Workbox dev SW registered and runtime-cached the graph pair.
const { chromium } = require('playwright');

void (async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  page.on('console', (m) => {
    if (/service worker|sw\.js|workbox/i.test(m.text())) console.log('[pg]', m.text());
  });
  await page.goto('http://localhost:5199', { waitUntil: 'networkidle' });
  await page.waitForTimeout(2500);
  await page.reload({ waitUntil: 'networkidle' }); // SW now controls → runtime cache engages
  await page.waitForTimeout(2500);
  const info = await page.evaluate(async () => {
    const regs = await navigator.serviceWorker.getRegistrations();
    const cacheKeys = await caches.keys();
    const cacheDump = {};
    for (const k of cacheKeys) {
      const c = await caches.open(k);
      const reqs = await c.keys();
      cacheDump[k] = reqs.map((r) => new URL(r.url).pathname);
    }
    return {
      regs: regs.map((r) => ({ scope: r.scope, active: r.active?.scriptURL })),
      cacheKeys,
      cacheDump,
    };
  });
  console.log(JSON.stringify(info, null, 2));
  await browser.close();
})();
