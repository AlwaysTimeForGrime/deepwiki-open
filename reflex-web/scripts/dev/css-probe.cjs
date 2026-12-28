// Check which Tailwind utility classes actually made it into the
// built CSS. Usage: node scripts/dev/css-probe.cjs class1 class2 ...
const fs = require('fs');
const path = require('path');

const dir = path.resolve(__dirname, '../../dist/assets');
const css = fs
  .readdirSync(dir)
  .filter((f) => f.endsWith('.css'))
  .map((f) => fs.readFileSync(path.join(dir, f), 'utf8'))
  .join('');

// Tailwind escapes special chars in selectors: [ ] ( ) , . : / % etc.
function escapeCls(c) {
  return c.replace(/[^a-zA-Z0-9_-]/g, (ch) => '\\' + ch);
}

for (const cls of process.argv.slice(2)) {
  const sel = '.' + escapeCls(cls);
  console.log(cls.padEnd(42), css.includes(sel) ? 'FOUND' : 'MISSING');
}
