import asyncio, json, sys, urllib.request

import websockets

TARGET_URL_SUBSTR = "localhost:5198"
DURATION_MS = 4000
CDP_PORT = 9223

ZOOM_JS = """
(async () => {
  const s = window.viewerSigma
  if (!s) return 'no sigma'
  const cam = s.getCamera()
  const g = s.getGraph()
  for (let i = 0; i < 30 && g.size === 0; i++) {
    const st = cam.getState()
    cam.setState({ x: st.x, y: st.y, ratio: st.ratio / 2 })
    await new Promise((r) => setTimeout(r, 400))
  }
  return 'zoomed, edges=' + g.size + ' nodes=' + g.order + ' ratio=' + cam.getState().ratio.toFixed(1)
})()
"""

PAN_JS = """
(async () => {
  const s = window.viewerSigma
  if (!s) return 'no sigma'
  const cam = s.getCamera()
  const start = cam.getState()
  const t0 = performance.now()
  await new Promise((resolve) => {
    const tick = (now) => {
      const t = (now - t0) / %d
      if (t >= 1) { resolve(); return }
      cam.setState({
        x: start.x + Math.sin(t * Math.PI * 4) * 200,
        y: start.y + Math.cos(t * Math.PI * 3) * 150,
        ratio: start.ratio * (1 + 0.4 * Math.sin(t * Math.PI)),
      })
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  })
  return 'done'
})()
""" % DURATION_MS


def get_browser_ws():
    v = json.load(urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/version"))
    return v["webSocketDebuggerUrl"]


def get_page_id():
    targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/list"))
    for t in targets:
        if t.get("type") == "page" and TARGET_URL_SUBSTR in t.get("url", ""):
            return t["id"]
    raise SystemExit("target page not found")


async def main():
    ws_url = get_browser_ws()
    page_id = get_page_id()
    print("attaching to page", page_id, flush=True)
    async with websockets.connect(ws_url, max_size=200 * 1024 * 1024) as ws:
        mid = 0
        session = {"id": None}

        async def cmd(method, params=None, sess=True):
            nonlocal mid
            mid += 1
            my_id = mid
            msg = {"id": my_id, "method": method, "params": params or {}}
            if sess and session["id"]:
                msg["sessionId"] = session["id"]
            await ws.send(json.dumps(msg))
            while True:
                r = json.loads(await ws.recv())
                if r.get("id") == my_id:
                    if "error" in r:
                        raise RuntimeError(r["error"])
                    return r.get("result", {})

        targets = await cmd("Target.getTargets", sess=False)
        attach = await cmd(
            "Target.attachToTarget",
            {"targetId": page_id, "flatten": True},
            sess=False,
        )
        session["id"] = attach["sessionId"]
        print("session", session["id"], flush=True)

        if "--zoomed" in sys.argv:
            zr = await cmd(
                "Runtime.evaluate",
                {"expression": ZOOM_JS, "awaitPromise": True, "returnByValue": True, "timeout": 10000},
            )
            print("zoom:", zr.get("result", {}).get("value"), flush=True)

        await cmd("Profiler.enable")
        await cmd("Profiler.setSamplingInterval", {"interval": 200})
        await cmd("Profiler.start")

        res = await cmd(
            "Runtime.evaluate",
            {
                "expression": PAN_JS,
                "awaitPromise": True,
                "returnByValue": True,
                "timeout": DURATION_MS + 20000,
            },
        )
        print("evaluate:", res.get("result", {}).get("value"), flush=True)

        prof = await cmd("Profiler.stop")
        profile = prof["profile"]
        out = sys.argv[1] if len(sys.argv) > 1 else "cpu-profile.json"
        with open(out, "w") as f:
            json.dump(profile, f)
        print("saved", out, flush=True)

        nodes = {n["id"]: n for n in profile["nodes"]}
        samples = profile.get("samples", [])
        interval = profile.get("samplingInterval", 1000)
        counts = {}
        for sid in samples:
            counts[sid] = counts.get(sid, 0) + 1
        rows = []
        for nid, cnt in counts.items():
            n = nodes.get(nid)
            if not n:
                continue
            cf = n["callFrame"]
            fn = cf.get("functionName") or "(anon)"
            url = cf.get("url", "").split("/")[-1] or "(native)"
            rows.append((cnt * interval / 1000.0, fn, url, cf.get("lineNumber", -1)))
        rows.sort(reverse=True)
        total = sum(r[0] for r in rows) or 1
        print(f"\n{'self ms':>9} {'%':>5}  function")
        for ms, fn, url, line in rows[:35]:
            print(f"{ms:9.1f} {100*ms/total:4.1f}%  {fn}  [{url}:{line}]")


asyncio.run(main())
