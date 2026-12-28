// font-audit: extract full font declarations per selector from a CSS file
const fs = require('fs');
const file = process.argv[2];
const sels = process.argv.slice(3);
const css = fs.readFileSync(file, 'utf8');
const re = /([^{}]+)\{([^{}]*)\}/g;
let m;
while ((m = re.exec(css))) {
  const sel = m[1].trim().replace(/\s+/g, ' ');
  if (!sels.some((s) => sel.includes(s))) continue;
  const body = m[2];
  // join each declaration, print font*/line-height ones in full
  const decls = body
    .split(';')
    .map((d) => d.trim())
    .filter(Boolean);
  const keep = decls.filter((d) => /^font(-|:|$)|^line-height/.test(d) || /^font:/.test(d));
  // font shorthand may span the decl text already since split on ';' keeps newlines
  const out = decls.filter((d) =>
    /font(-size|-family|-weight|-style)?\s*:|line-height\s*:/.test(d),
  );
  if (out.length)
    console.log(`=== ${sel} ===\n${out.map((d) => d.replace(/\s+/g, ' ')).join('; ')};`);
}
