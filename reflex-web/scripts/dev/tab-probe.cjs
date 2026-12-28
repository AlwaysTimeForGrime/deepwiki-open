// Deep box metrics for .tab and .tabbar.
const { chromium } = require('playwright');

void (async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1600, height: 1000 } });
  await p.goto('http://localhost:5199', { waitUntil: 'networkidle' });
  await p.waitForSelector('#panel .tab', { timeout: 15000 });
  const r = await p.evaluate(() => {
    const pick = (el) => {
      if (!el) return null;
      const cs = getComputedStyle(el);
      const rect = el.getBoundingClientRect();
      return {
        cls: el.className,
        rect: `${rect.y.toFixed(2)}/${rect.height.toFixed(2)}`,
        offH: el.offsetHeight,
        clientH: el.clientHeight,
        scrollH: el.scrollHeight,
        pad: `${cs.paddingTop}/${cs.paddingBottom}`,
        bord: `${cs.borderTopWidth}/${cs.borderBottomWidth}/${cs.borderLeftWidth}`,
        lh: cs.lineHeight,
        disp: cs.display,
        box: cs.boxSizing,
        fs: cs.fontSize,
      };
    };
    const tabbar = document.querySelector('.tabbar');
    const tab = document.querySelector('.tab');
    const kids = tab
      ? [...tab.children].map((k) => ({
          tag: k.tagName,
          cls: String(k.className).slice(0, 40),
          ...pick(k),
        }))
      : [];
    return { tabbar: pick(tabbar), tab: pick(tab), kids };
  });
  console.log(JSON.stringify(r, null, 1));
  await b.close();
})();
