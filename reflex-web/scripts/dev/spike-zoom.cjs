// deckgl zoom shot: find densest cell, setView zoomed in, screenshot
// usage: node spike-zoom.cjs <out.png> [zoomDelta] [noreload]
const fs = require('fs');
const path = require('path');
const WS = 'ws://localhost:9222/devtools/page/346B4AA7A7D8EDBE04A010EC190084A3';
const out = process.argv[2] || path.join(__dirname, '..', '..', 'shots', 'spike-zoom.png');
const delta = process.argv[3] || '3';
const doReload = process.argv[4] !== 'noreload';

const FIND_JS = `(() => {
  const v = window.__viewer; if (!v) return 'no viewer';
  return fetch('/graph.json').then(r=>r.json()).then(g=>{
    const nodes=g.nodes;
    let minX=1e18,maxX=-1e18,minY=1e18,maxY=-1e18;
    for(const n of nodes){minX=Math.min(minX,n.x);maxX=Math.max(maxX,n.x);minY=Math.min(minY,n.y);maxY=Math.max(maxY,n.y);}
    const CELL=150, gw=Math.ceil((maxX-minX)/CELL)+1, gh=Math.ceil((maxY-minY)/CELL)+1;
    const c=new Uint32Array(gw*gh);
    for(const n of nodes){const gx=Math.min(gw-1,Math.max(0,Math.floor((n.x-minX)/CELL))),gy=Math.min(gh-1,Math.max(0,Math.floor((n.y-minY)/CELL)));c[gy*gw+gx]++;}
    let bi=0; for(let i=1;i<c.length;i++) if(c[i]>c[bi]) bi=i;
    const gx=bi%gw, gy=Math.floor(bi/gw);
    const cx=minX+(gx+0.5)*CELL, cy=minY+(gy+0.5)*CELL;
    // absolute zoom (log2 px/unit): ~1.0 ≈ 2px/unit, the dense-view level
    const z=${delta};
    v.setView({x:cx,y:cy,zoom:z});
    return 'ok z='+z.toFixed(2);
  });
})()`;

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
    if (doReload) {
      await send('Page.reload', { ignoreCache: true });
      await sleep(3000);
    }
    for (let i = 0; i < 90; i++) {
      await sleep(1000);
      const r = await send('Runtime.evaluate', {
        expression: '!!window.__viewer && window.__viewer.isSettled && window.__viewer.isSettled()',
        returnByValue: true,
      });
      if (r.result?.value === true) break;
      if (i === 89) console.error('WARN: viewer never settled');
    }
    const ev = await send('Runtime.evaluate', {
      expression: FIND_JS,
      awaitPromise: true,
      returnByValue: true,
    });
    console.log(
      'view:',
      JSON.stringify(ev.result?.value ?? ev.exceptionDetails ?? ev).slice(0, 200),
    );
    // wait for the new window to stream in and settle
    for (let i = 0; i < 30; i++) {
      await sleep(1000);
      const r = await send('Runtime.evaluate', {
        expression: 'window.__viewer && window.__viewer.isSettled()',
        returnByValue: true,
      });
      if (r.result?.value === true) break;
    }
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
}, 150000);
