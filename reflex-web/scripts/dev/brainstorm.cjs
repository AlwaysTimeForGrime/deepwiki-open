// 5 separate brainstorm calls on one image, each with a different angle
// usage: node brainstorm.cjs <image> [model]
const fs = require('fs');
const path = require('path');

const img = process.argv[2];
const model = process.argv[3] || 'gpt-5.4-mini';
const data = fs.readFileSync(img);
const mime = 'image/png';

const ANGLES = [
  'Aesthetic polish: propose ONE concrete visual change that would make this graph render look more beautiful/designed — name the exact mechanism.',
  'Readability: propose ONE concrete change that would help a viewer parse structure faster in this dense view — name the exact mechanism.',
  'Depth/space: propose ONE concrete change that would strengthen the sense of depth/layering — name the exact mechanism.',
  'Color: propose ONE concrete change to the color usage that would improve separation or mood — name the exact mechanism.',
  'Interaction-adjacent visual: propose ONE visual change (no new UI panels) that would make hover/click exploration feel better — name the exact mechanism.',
];

const CONTEXT =
  'You are looking at a screenshot from a WebGPU node-link graph renderer for a ' +
  'code/dependency database explorer (~8600 nodes, ~50k edges). It uses compute-cull ' +
  'LOD, screen-space density gating, additive glow, MSAA, pastel group-colored edges, ' +
  'saturated node colors, depth-encoded rims/saturation, and hover focus-dimming. ' +
  'Answer in 2-3 sentences, concrete mechanism only, no caveats. ';

void (async () => {
  for (let i = 0; i < ANGLES.length; i++) {
    const res = await fetch('https://api.openai.com/v1/chat/completions', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${process.env.OPENAI_API_KEY}`,
      },
      body: JSON.stringify({
        model,
        max_completion_tokens: 4000,
        messages: [
          {
            role: 'user',
            content: [
              { type: 'text', text: CONTEXT + ANGLES[i] },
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
    console.log(`\n=== BRAINSTORM ${i + 1}/5 [${ANGLES[i].split(':')[0]}] ===`);
    if (j.error) console.log('API error:', JSON.stringify(j.error));
    else console.log(j.choices[0].message.content);
  }
})();
