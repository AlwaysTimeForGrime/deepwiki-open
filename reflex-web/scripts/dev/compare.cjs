// pairwise visual comparison: which screenshot is better?
// usage: node compare.cjs <imgA> <imgB> [model] [prompt]
const fs = require('fs');
const path = require('path');

const imgA = process.argv[2];
const imgB = process.argv[3];
const model = process.argv[4] || 'gpt-5.4-mini';
const prompt =
  process.argv[5] ||
  'Image 1 is the PREVIOUS render, Image 2 is the NEW render of the same ' +
    'zoomed-in dense core of a WebGPU node-link graph renderer. Which is more ' +
    'visually appealing and usable as a graph explorer demo? Compare directly: ' +
    'readability, artifacts, aesthetics. End with a clear verdict: A, B, or tie.';

const toDataUrl = (p) => {
  const ext = path.extname(p).slice(1) || 'png';
  const mime = ext === 'jpg' ? 'image/jpeg' : `image/${ext}`;
  return `data:${mime};base64,${fs.readFileSync(p).toString('base64')}`;
};

void (async () => {
  const res = await fetch('https://api.openai.com/v1/chat/completions', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${process.env.OPENAI_API_KEY}`,
    },
    body: JSON.stringify({
      model,
      max_completion_tokens: 8000,
      messages: [
        {
          role: 'user',
          content: [
            { type: 'text', text: prompt },
            { type: 'image_url', image_url: { url: toDataUrl(imgA) } },
            { type: 'image_url', image_url: { url: toDataUrl(imgB) } },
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
