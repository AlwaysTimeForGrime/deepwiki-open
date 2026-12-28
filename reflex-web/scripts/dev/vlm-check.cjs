// Send screenshots to a vision model for visual QA.
// Usage: node scripts/dev/vlm-check.cjs "prompt" img1.png [img2.png ...]
// Env: OPENAI_API_KEY (required), VLM_MODEL (default gpt-5.4-mini)
const fs = require('fs');
const path = require('path');

const [prompt, ...files] = process.argv.slice(2);
if (!prompt || !files.length) {
  console.error('usage: vlm-check.cjs "prompt" img1.png [img2.png ...]');
  process.exit(1);
}
const key = process.env.OPENAI_API_KEY;
if (!key) {
  console.error('OPENAI_API_KEY not set');
  process.exit(1);
}
const model = process.env.VLM_MODEL || 'gpt-5.4-mini';

const content = [
  { type: 'text', text: prompt },
  ...files.map((f) => ({
    type: 'image_url',
    image_url: {
      url: `data:image/png;base64,${fs.readFileSync(path.resolve(f)).toString('base64')}`,
    },
  })),
];

fetch('https://api.openai.com/v1/chat/completions', {
  method: 'POST',
  headers: { 'content-type': 'application/json', authorization: `Bearer ${key}` },
  body: JSON.stringify({
    model,
    messages: [{ role: 'user', content }],
    max_completion_tokens: 2000,
  }),
})
  .then(async (r) => {
    const j = await r.json();
    if (!r.ok) {
      console.error(`HTTP ${r.status}:`, JSON.stringify(j.error ?? j).slice(0, 800));
      process.exit(1);
    }
    console.log(j.choices?.[0]?.message?.content ?? JSON.stringify(j).slice(0, 800));
  })
  .catch((e) => {
    console.error(e);
    process.exit(1);
  });
