// deckgl eval driver: open spike.html, wait for viewer, settle, screenshot
// usage: node spike-shot.cjs <out.png> [reload]
const fs = require('fs');
const path = require('path');
const WS = 'ws://localhost:9222/devtools/page/346B4AA7A7D8EDBE04A010EC190084A3';
const out = process.argv[2] || path.join(__dirname, '..', '..', 'shots', 'spike.png');
const doReload = process.argv[3] !== 'noreload';

const ws = new WebSocket(WS);
let id = 0;
const pending = new Map();
const send = (method, params = {}) =>
  new Promise((res, rej) => {
    const mid = ++id;
    pending.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method, params }));
  });
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { res, rej } = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
  }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
ws.onopen = async () => {
  try {
    await send('Page.enable');
    await send('Page.navigate', { url: 'http://localhost:5199/spike.html' });
    await sleep(3000);
    if (doReload) {
      await send('Page.reload', { ignoreCache: true });
    }
    // wait for the viewer debug hook (graph decode + first window)
    for (let i = 0; i < 90; i++) {
      await sleep(1000);
      const r = await send('Runtime.evaluate', {
        expression: '!!window.__viewer && window.__viewer.isSettled && window.__viewer.isSettled()',
        returnByValue: true,
      });
      if (r.result?.value === true) break;
      if (i === 89) console.error('WARN: viewer never settled');
    }
    // park cursor away from nodes (bottom-left over empty canvas)
    await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 30, y: 800 });
    await sleep(600);
    const shot = await send('Page.captureScreenshot', { format: 'png' });
    fs.mkdirSync(path.dirname(out), { recursive: true });
    fs.writeFileSync(out, Buffer.from(shot.data, 'base64'));
    console.log('saved', out, fs.statSync(out).size, 'bytes');
  } catch (e) {
    console.error('ERR', e.message);
  }
  ws.close();
  process.exit(0);
};
ws.onerror = (e) => {
  console.error('WS error', e.message || e);
  process.exit(1);
};
setTimeout(() => {
  console.error('timeout');
  process.exit(1);
}, 120000);
