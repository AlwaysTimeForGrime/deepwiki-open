// Dump computed styles for panel elements — verify utility
// translations match the legacy declarations they replaced.
// Usage: node scripts/dev/computed-dump.cjs
const { chromium } = require('playwright');

const PROPS = [
  'font-family',
  'font-size',
  'font-weight',
  'line-height',
  'letter-spacing',
  'color',
  'margin',
  'padding',
  'gap',
  'display',
  'border-radius',
  'background-color',
  'text-transform',
];

const TARGETS = [
  ['.tabbar', 'tabbar'],
  ['.tab.active', 'tab.active'],
  ['.tab:not(.active)', 'tab'],
  ['.sect-title', 'sect-title'],
  ['.sect-title-sub', 'sect-title.sub'],
  ['.sc-head', 'sc-head'],
  ['.sc-count', 'sc-count'],
  ['.chk', 'chk'],
  ['.lg', 'lg'],
  ['.reltable', 'reltable'],
  ['.fld', 'fld'],
  ['.fld > span', 'fld>span'],
  ['.hist', 'hist'],
  ['.hist i', 'hist i'],
  ['.dbg', 'dbg'],
  ['.dbg .v', 'dbg .v'],
  ['.dbg-clear', 'dbg-clear'],
  ['.svcrow', 'svcrow'],
  ['.expand-btn', 'expand-btn'],
  ['.tabbody', 'tabbody'],
  ['.sect', 'sect'],
  ['.sch-sub', 'sch-sub'],
  ['.phrase-btn', 'phrase-btn'],
  ['.ph-label', 'ph-label'],
  ['.ph-chev', 'ph-chev'],
  ['.btn-ghost', 'btn-ghost'],
  ['.btn-soft', 'btn-soft'],
  ['.btn-danger', 'btn-danger'],
  ['.btn-toggle', 'btn-toggle'],
  ['.sc-grid button', 'sc-grid button'],
  ['.sc-span', 'sc-span'],
];

void (async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  await page.goto('http://localhost:5199', { waitUntil: 'networkidle' });
  await page.waitForSelector('#panel .tabbar', { timeout: 15000 });
  // open Scenes tab for phrase-btn/btn coverage, Debug for dbg
  await page.click('.tab >> nth=2');
  await page.waitForTimeout(300);
  const out = await page.evaluate(
    ({ PROPS, TARGETS }) => {
      const res = {};
      for (const [sel, name] of TARGETS) {
        const el = document.querySelector(sel);
        if (!el) {
          res[name] = 'NOT FOUND';
          continue;
        }
        const cs = getComputedStyle(el);
        res[name] = Object.fromEntries(PROPS.map((p) => [p, cs.getPropertyValue(p)]));
      }
      return res;
    },
    { PROPS, TARGETS },
  );
  for (const [name, styles] of Object.entries(out)) {
    if (styles === 'NOT FOUND') {
      console.log(`\n=== ${name}: NOT FOUND`);
      continue;
    }
    console.log(`\n=== ${name}`);
    for (const [p, v] of Object.entries(styles)) console.log(`  ${p}: ${v}`);
  }
  await browser.close();
})();
