// ASCII heatmap of pixel diffs between two same-size PNGs.
// Usage: node scripts/dev/pngdiff-heat.cjs a.png b.png [blockSize]
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const [fa, fb, BS] = process.argv.slice(2);
const block = +(BS || 20);

async function px(page, f) {
  const b64 = fs.readFileSync(path.resolve(f)).toString('base64');
  return page.evaluate(async (b64) => {
    const i = new Image();
    i.src = 'data:image/png;base64,' + b64;
    await i.decode();
    const c = document.createElement('canvas');
    c.width = i.width;
    c.height = i.height;
    const x = c.getContext('2d');
    x.drawImage(i, 0, 0);
    return { d: x.getImageData(0, 0, i.width, i.height).data, w: i.width, h: i.height };
  }, b64);
}

void (async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const a = await px(page, fa);
  const b = await px(page, fb);
  const bw = Math.ceil(a.w / block);
  const bh = Math.ceil(a.h / block);
  const grid = Array.from({ length: bh }, () => new Array(bw).fill(0));
  let maxd = 0;
  for (let y = 0; y < a.h; y++) {
    for (let x = 0; x < a.w; x++) {
      const i = (y * a.w + x) * 4;
      const d =
        Math.abs(a.d[i] - b.d[i]) +
        Math.abs(a.d[i + 1] - b.d[i + 1]) +
        Math.abs(a.d[i + 2] - b.d[i + 2]);
      if (d > maxd) maxd = d;
      if (d > 24) grid[Math.floor(y / block)][Math.floor(x / block)]++;
    }
  }
  const chars = ' .:-=+*#%@';
  let total = 0;
  for (const row of grid) for (const v of row) total += v;
  const max = Math.max(...grid.flat());
  console.log(
    `max channel-sum diff: ${maxd}, total>24: ${total}, block=${block}px, max cell=${max}`,
  );
  for (const row of grid) {
    console.log(
      row.map((v) => chars[Math.min(9, Math.floor((v / Math.max(1, max)) * 10))]).join(''),
    );
  }
  await browser.close();
})();
