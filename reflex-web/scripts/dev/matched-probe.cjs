// List every style rule whose selector matches #panel, in sheet order.
const { chromium } = require('playwright');

void (async () => {
  const b = await chromium.launch();
  const p = await b.newPage();
  await p.goto('http://localhost:5199', { waitUntil: 'networkidle' });
  await p.waitForSelector('#panel', { timeout: 15000 });
  const r = await p.evaluate(() => {
    const el = document.getElementById('panel');
    const hits = [];
    const walk = (list, layer, si) => {
      for (const r of list) {
        if (r.cssRules && r.cssRules.length) {
          walk(r.cssRules, r.name || layer, si);
        }
        if (r.selectorText == null) continue;
        let ok = false;
        try {
          ok = el.matches(r.selectorText);
        } catch (e) {}
        if (ok) {
          const borderish =
            r.style.border ||
            r.style.borderTopWidth ||
            r.style.borderWidth ||
            r.style.getPropertyValue('border');
          hits.push(
            `sheet${si} layer=${layer || 'UNLAYERED'} sel=${r.selectorText.slice(0, 80)}${borderish ? ' BORDER=' + borderish : ''}`,
          );
        }
      }
    };
    [...document.styleSheets].forEach((ss, si) => {
      let rules;
      try {
        rules = ss.cssRules;
      } catch (e) {
        return;
      }
      walk(rules, '', si);
    });
    return hits;
  });
  console.log(r.join('\n'));
  await b.close();
})();
