// Dump computed font styles for key rail elements.
const { chromium } = require('playwright');

const SELS = [
  '#panel',
  '.tabbar',
  '.tab',
  '.tab.on',
  '.sect-title',
  '.phrase-btn',
  '.chk label, .chk',
  '.svcrow',
  '#panel button',
  '#panel select',
  '.sc-count',
  '.jkh, .jline',
];

void (async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1600, height: 1000 } });
  await p.goto('http://localhost:5199', { waitUntil: 'networkidle' });
  await p.waitForSelector('#panel', { timeout: 15000 });
  const r = await p.evaluate((sels) => {
    const props = [
      'font-family',
      'font-size',
      'font-weight',
      'line-height',
      'letter-spacing',
      'font-synthesis',
      'font-kerning',
      'text-rendering',
      '-webkit-font-smoothing',
    ];
    return sels.map((s) => {
      const el = document.querySelector(s);
      if (!el) return `${s} :: MISSING`;
      const cs = getComputedStyle(el);
      const parts = props.map((k) => `${k}=${cs.getPropertyValue(k)}`);
      const rect = el.getBoundingClientRect();
      return `${s} :: ${parts.join(' | ')} :: y=${rect.y.toFixed(1)} h=${rect.height.toFixed(1)}`;
    });
  }, SELS);
  console.log(r.join('\n'));
  await b.close();
})();
