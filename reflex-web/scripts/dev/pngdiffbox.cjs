// Bounding boxes of differing pixels (channel-sum > threshold), optionally clipped.
// Usage: node scripts/dev/pngdiffbox.cjs a.png b.png [x0 y0 x1 y1] [thresh]
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const [fa, fb, ...rest] = process.argv.slice(2);
const clip = rest.length >= 4 ? rest.slice(0, 4).map(Number) : null;
const thresh = rest.length >= 5 ? +rest[4] : 24;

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
      return { w: img.width, h: img.height, d: ctx.getImageData(0, 0, img.width, img.height).data };
    }, b64);
  };
  const A = await load(fa);
  const B = await load(fb);
  const [cx0, cy0, cx1, cy1] = clip || [0, 0, A.w, A.h];
  let minX = 1e9,
    minY = 1e9,
    maxX = -1,
    maxY = -1,
    n = 0;
  const rows = {};
  for (let y = cy0; y < cy1; y++) {
    for (let x = cx0; x < cx1; x++) {
      const i = (y * A.w + x) * 4;
      const d =
        Math.abs(A.d[i] - B.d[i]) +
        Math.abs(A.d[i + 1] - B.d[i + 1]) +
        Math.abs(A.d[i + 2] - B.d[i + 2]) +
        Math.abs(A.d[i + 3] - B.d[i + 3]);
      if (d > thresh) {
        n++;
        rows[y] = (rows[y] || 0) + 1;
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
  }
  console.log(`diff px: ${n}  bbox: x${minX}-${maxX} y${minY}-${maxY}`);
  const yr = Object.keys(rows)
    .map(Number)
    .sort((a, b) => a - b);
  // compress consecutive rows into bands
  const bands = [];
  for (const y of yr) {
    const last = bands[bands.length - 1];
    if (last && y <= last[1] + 1) last[1] = y;
    else bands.push([y, y]);
  }
  console.log('row bands:', bands.map(([a, b]) => `${a}-${b}`).join(' '));
  await b.close();
})();
