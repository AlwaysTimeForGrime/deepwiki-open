// one-shot screenshot sink: POST /shot?name=x.png writes body to ./shots/x.png
const http = require('http');
const fs = require('fs');
const path = require('path');
const dir = path.join(__dirname, '..', '..', 'shots');
fs.mkdirSync(dir, { recursive: true });
http
  .createServer((req, res) => {
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', '*');
    if (req.method === 'OPTIONS') {
      res.writeHead(204);
      return res.end();
    }
    if (req.method !== 'POST') {
      res.writeHead(404);
      return res.end();
    }
    const name = (new URL(req.url, 'http://x').searchParams.get('name') || 'shot.png').replace(
      /[^\w.-]/g,
      '_',
    );
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => {
      fs.writeFileSync(path.join(dir, name), Buffer.concat(chunks));
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ ok: true, bytes: Buffer.concat(chunks).length }));
    });
  })
  .listen(5399, () => console.log('shot-sink on :5399'));
