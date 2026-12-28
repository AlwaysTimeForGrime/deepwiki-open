// Crop a rect out of a PNG via headless Chromium canvas.
// Usage: node scripts/dev/pngcrop.cjs in.png out.png x y w h [scale]
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const [inp, out, X, Y, W, H, SCALE] = process.argv.slice(2);
const x = +X,
  y = +Y,
  w = +W,
  h = +H,
  s = +(SCALE || 1);

void (async () => {
  const b64 = fs.readFileSync(path.resolve(inp)).toString('base64');
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const dataUrl = await page.evaluate(
    async ({ b64, x, y, w, h, s }) => {
      const img = new Image();
      img.src = 'data:image/png;base64,' + b64;
      await img.decode();
      const c = document.createElement('canvas');
      c.width = Math.round(w * s);
      c.height = Math.round(h * s);
      const ctx = c.getContext('2d');
      ctx.drawImage(img, x, y, w, h, 0, 0, c.width, c.height);
      return c.toDataURL('image/png');
    },
    { b64, x, y, w, h, s },
  );
  fs.writeFileSync(path.resolve(out), Buffer.from(dataUrl.split(',')[1], 'base64'));
  await browser.close();
  console.log(`wrote ${out} (${w}x${h} @${s}x)`);
})();
