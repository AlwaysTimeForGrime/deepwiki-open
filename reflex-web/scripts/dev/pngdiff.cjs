// One-off visual diff: loads old/new PNG pairs in headless Chromium,
// draws both to canvases, reports % of pixels differing beyond a
// per-channel threshold. Usage: node scripts/dev/pngdiff.cjs <dirA> <dirB> [names...]
const { chromium } = require('playwright');
const path = require('path');

const [dirA, dirB, ...names] = process.argv.slice(2);
const files = names.length ? names : ['graph', 'table', 'json', 'palette'];

async function loadPixels(page, file) {
  const b64 = require('fs').readFileSync(file).toString('base64');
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
  const browser = await chromium.launch();
  const page = await browser.newPage();
  for (const name of files) {
    const a = await loadPixels(page, path.join(dirA, name + '.png'));
    const b = await loadPixels(page, path.join(dirB, name + '.png'));
    if (a.w !== b.w || a.h !== b.h) {
      console.log(`${name}: SIZE DIFF ${a.w}x${a.h} vs ${b.w}x${b.h}`);
      continue;
    }
    let diff = 0;
    const n = a.w * a.h;
    for (let i = 0; i < a.data.length; i += 4) {
      const d =
        Math.abs(a.data[i] - b.data[i]) +
        Math.abs(a.data[i + 1] - b.data[i + 1]) +
        Math.abs(a.data[i + 2] - b.data[i + 2]) +
        Math.abs(a.data[i + 3] - b.data[i + 3]);
      if (d > 24) diff++;
    }
    console.log(`${name}: ${(100 * diff) / n}% pixels differ (${diff}/${n})`);
  }
  await browser.close();
})();
