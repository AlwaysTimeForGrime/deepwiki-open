// capture fit-view (whole graph) screenshot via CDP
// usage: node fitshot.cjs <out.png> [reload]
const fs = require('fs');
const path = require('path');
const WS = 'ws://localhost:9222/devtools/page/346B4AA7A7D8EDBE04A010EC190084A3';
const out = process.argv[2] || path.join(__dirname, '..', '..', 'shots', 'fit.png');
const doReload = process.argv[3] !== 'noreload';

const CAM_JS = `async () => {
  const g = await (await fetch('/graph.json')).json();
  let minX=1e18,maxX=-1e18,minY=1e18,maxY=-1e18;
  for (const n of g.nodes){minX=Math.min(minX,n.x);maxX=Math.max(maxX,n.x);minY=Math.min(minY,n.y);maxY=Math.max(maxY,n.y);}
  const cam=window.__cam;
  cam.cx=(minX+maxX)/2; cam.cy=(minY+maxY)/2;
  cam.zoom=Math.min(innerWidth/(maxX-minX), innerHeight/(maxY-minY))*0.9; cam.fitted=true;
  return 'ok';
}`;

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
    if (doReload) await send('Page.reload', { ignoreCache: true });
    for (let i = 0; i < 60; i++) {
      await sleep(1000);
      const r = await send('Runtime.evaluate', {
        expression: '!!window.__cam',
        returnByValue: true,
      });
      if (r.result?.value === true) break;
      if (i === 59) console.error('WARN: __cam never appeared');
    }
    const ev = await send('Runtime.evaluate', {
      expression: `(${CAM_JS})()`,
      awaitPromise: true,
      returnByValue: true,
    });
    if (ev.exceptionDetails)
      console.error('cam err', JSON.stringify(ev.exceptionDetails).slice(0, 300));
    await sleep(800);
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
}, 40000);
