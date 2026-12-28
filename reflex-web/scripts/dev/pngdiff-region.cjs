// Region histogram of pixel diffs between two PNGs — where are the
// changes concentrated? Usage: node scripts/dev/pngdiff-region.cjs <a.png> <b.png>
const { chromium } = require('playwright');
const fs = require('fs');

async function loadPixels(page, file) {
  const b64 = fs.readFileSync(file).toString('base64');
  return page.evaluate(async (b64) => {
    const img = new Image();
    img.src = 'data:image/png;base64,' + b64;
    await img.decode();
    const c = document.createElement('canvas');
    c.width = img.width;
    c.height = img.height;
    const ctx = c.getContext('2d');
    ctx.drawImage(img, 0, 0);
    return {
      w: img.width,
      h: img.height,
      data: ctx.getImageData(0, 0, img.width, img.height).data,
    };
  }, b64);
}

void (async () => {
  const [fa, fb] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const a = await loadPixels(page, fa);
  const b = await loadPixels(page, fb);
  const bands = 10;
  const counts = new Array(bands).fill(0);
  const cols = 8;
  const colCounts = new Array(cols).fill(0);
  let diff = 0;
  for (let y = 0; y < a.h; y++) {
    for (let x = 0; x < a.w; x++) {
      const i = (y * a.w + x) * 4;
      const d =
        Math.abs(a.data[i] - b.data[i]) +
        Math.abs(a.data[i + 1] - b.data[i + 1]) +
        Math.abs(a.data[i + 2] - b.data[i + 2]) +
        Math.abs(a.data[i + 3] - b.data[i + 3]);
      if (d > 24) {
        diff++;
        counts[Math.min(bands - 1, Math.floor((y / a.h) * bands))]++;
        colCounts[Math.min(cols - 1, Math.floor((x / a.w) * cols))]++;
      }
    }
  }
  console.log(`${fa} vs ${fb}: ${diff} px`);
  console.log('row bands (top→bottom):', counts.map((c) => c.toLocaleString()).join(' '));
  console.log('col bands (left→right):', colCounts.map((c) => c.toLocaleString()).join(' '));
  await browser.close();
})();
