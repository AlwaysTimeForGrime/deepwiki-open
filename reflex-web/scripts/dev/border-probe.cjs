// Dump every rule that could set border on #panel, with its layer.
const { chromium } = require('playwright');

void (async () => {
  const b = await chromium.launch();
  const p = await b.newPage();
  await p.goto('http://localhost:5199', { waitUntil: 'networkidle' });
  const r = await p.evaluate(() => {
    const el = document.getElementById('panel');
    const cs = getComputedStyle(el);
    const hits = [];
    const walk = (list, layer, si) => {
      for (const r of list) {
        if (r.cssRules) {
          walk(r.cssRules, r.name || layer, si);
          continue;
        }
        if (!r.selectorText || !r.style) continue;
        const st = r.style;
        const setsBorder = st.border || st.borderTop || st.borderTopWidth || st.borderWidth;
        if (!setsBorder) continue;
        const sel = r.selectorText;
        const relevant =
          sel === '*' ||
          sel.startsWith('*') ||
          sel.includes('#panel') ||
          sel === 'html' ||
          sel === 'body';
        if (relevant)
          hits.push(
            `sheet${si} layer=${layer || 'unlayered'} sel=${sel.slice(0, 70)} -> border:${st.border || st.borderTopWidth || ''}`,
          );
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
    return {
      cls: el.className,
      bw: cs.borderTopWidth,
      bc: cs.borderTopColor,
      bstyle: cs.borderTopStyle,
      hits,
    };
  });
  console.log(JSON.stringify(r, null, 1));
  await b.close();
})();
