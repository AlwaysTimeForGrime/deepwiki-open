// ask a vision model to describe a screenshot
// usage: node vision.cjs <image-path> [prompt]
const fs = require('fs');
const path = require('path');

const img = process.argv[2];
const model = process.argv[3] || 'gpt-4o-mini';
const prompt =
  process.argv[4] ||
  'This is a screenshot of a WebGPU node-link graph renderer. ' +
    'Describe precisely: (1) what the graph looks like overall, (2) any visual ' +
    'artifacts — speckle, noise, blockiness, jagged edges, banding, weird colors, ' +
    '(3) whether dense regions look smooth or gritty, (4) anything that looks broken. ' +
    'Be concrete and specific.';

const data = fs.readFileSync(img);
const ext = path.extname(img).slice(1) || 'png';
const mime = ext === 'jpg' ? 'image/jpeg' : `image/${ext}`;

void (async () => {
  const res = await fetch('https://api.openai.com/v1/chat/completions', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${process.env.OPENAI_API_KEY}`,
    },
    body: JSON.stringify({
      model,
      max_completion_tokens: 32000,
      messages: [
        {
          role: 'user',
          content: [
            { type: 'text', text: prompt },
            {
              type: 'image_url',
              image_url: { url: `data:${mime};base64,${data.toString('base64')}` },
            },
          ],
        },
      ],
    }),
  });
  const j = await res.json();
  if (j.error) {
    console.error('API error:', JSON.stringify(j.error));
    process.exit(1);
  }
  console.log(j.choices[0].message.content);
})();
