// Print RGB values at given x,y for two PNGs (for eyeballing color deltas).
// Usage: node scripts/dev/pngpx.cjs a.png b.png x,y x,y ...
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const [fa, fb, ...pts] = process.argv.slice(2);

void (async () => {
  const b = await chromium.launch();
  const p = await b.newPage();
  const load = async (f) => {
    const b64 = fs.readFileSync(path.resolve(f)).toString('base64');
    return p.evaluate(async (b64) => {
      const img = new Image();
      img.src = 'data:image/png;base64,' + b64;
      await img.decode();
      const c = document.createElement('canvas');
      c.width = img.width;
      c.height = img.height;
      const ctx = c.getContext('2d');
      ctx.drawImage(img, 0, 0);
      return ctx.getImageData(0, 0, img.width, img.height).data;
    }, b64);
  };
  const A = await load(fa);
  const B = await load(fb);
  for (const pt of pts) {
    const [x, y] = pt.split(',').map(Number);
    const i = (y * 1600 + x) * 4; // assumes 1600w
    const px = (d) => [d[i], d[i + 1], d[i + 2], d[i + 3]].join(',');
    console.log(`${pt}: A=${px(A)} B=${px(B)}`);
  }
  await b.close();
})();
