/* Minimap — GoF View. Bakes the static node field once to an offscreen
 * canvas, then each RAF draws only the camera viewport rect. */

import { meta } from '../data/graph'
import { showMinimap, viewer } from '../core/state'

export function initMinimap() {
  const mm = document.getElementById('minimap') as HTMLCanvasElement | null
  const mmCtx = mm?.getContext('2d') ?? null
  if (!mm || !mmCtx) return
  const container = document.getElementById('graph') as HTMLDivElement

  const MW = mm.width
  const MH = mm.height
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity
  for (const n of meta.nodes) {
    if (n.x < minX) minX = n.x
    if (n.x > maxX) maxX = n.x
    if (n.y < minY) minY = n.y
    if (n.y > maxY) maxY = n.y
  }
  const worldW = maxX - minX || 1
  const worldH = maxY - minY || 1
  const mmScale = Math.min(MW / worldW, MH / worldH)
  const mmOX = (MW - worldW * mmScale) / 2
  const mmOY = (MH - worldH * mmScale) / 2
  const w2m = (x: number, y: number) => ({
    x: mmOX + (x - minX) * mmScale,
    y: mmOY + (y - minY) * mmScale,
  })
  // bake the node field once — static, colored by authored node color
  const off = document.createElement('canvas')
  off.width = MW
  off.height = MH
  const octx = off.getContext('2d')!
  octx.fillStyle = 'rgba(10,13,20,0.72)'
  octx.fillRect(0, 0, MW, MH)
  for (const n of meta.nodes) {
    const p = w2m(n.x, n.y)
    octx.fillStyle = n.color || '#888'
    const s = Math.max(1, Math.min(3, Math.sqrt(n.size) * mmScale * 0.4))
    octx.fillRect(p.x - s / 2, p.y - s / 2, s, s)
  }
  let lastVisible = true
  const setVisible = (on: boolean) => {
    if (on === lastVisible) return
    lastVisible = on
    mm.style.display = on ? 'block' : 'none'
  }

  /* click/drag pans the main view: click recenters on the cursor's world
   * point; drag moves the viewport rect while preserving the grab offset
   * between cursor and view center. */
  const m2w = (px: number, py: number) => ({
    x: minX + (px - mmOX) / mmScale,
    y: minY + (py - mmOY) / mmScale,
  })
  let gesture: {
    sx: number
    sy: number
    wx: number
    wy: number
    moved: boolean
  } | null = null
  mm.addEventListener('pointerdown', (e) => {
    const v = viewer?.getView()
    if (!v) return
    mm.setPointerCapture(e.pointerId)
    const w = m2w(e.offsetX, e.offsetY)
    gesture = {
      sx: e.offsetX,
      sy: e.offsetY,
      wx: w.x - v.x,
      wy: w.y - v.y,
      moved: false,
    }
  })
  mm.addEventListener('pointermove', (e) => {
    if (!gesture || !viewer) return
    if (
      !gesture.moved &&
      Math.abs(e.offsetX - gesture.sx) + Math.abs(e.offsetY - gesture.sy) > 3
    )
      gesture.moved = true
    if (!gesture.moved) return
    const w = m2w(e.offsetX, e.offsetY)
    viewer.setView({
      x: w.x - gesture.wx,
      y: w.y - gesture.wy,
      zoom: viewer.getView().zoom,
    })
  })
  mm.addEventListener('pointerup', (e) => {
    if (!gesture) return
    if (!gesture.moved && viewer) {
      const w = m2w(e.offsetX, e.offsetY)
      viewer.setView({ ...w, zoom: viewer.getView().zoom })
    }
    gesture = null
  })

  let lastKey = ''
  const drawMinimap = () => {
    setVisible(showMinimap)
    if (!viewer || !showMinimap) return
    const v = viewer.getView()
    const key = `${v.x.toFixed(1)},${v.y.toFixed(1)},${v.zoom.toFixed(3)}`
    if (key === lastKey) return
    lastKey = key
    mmCtx.clearRect(0, 0, MW, MH)
    mmCtx.drawImage(off, 0, 0)
    // view.zoom is log2 px per layout unit -> world units per screen px
    const pxPerUnit = Math.pow(2, v.zoom)
    const hw = container.clientWidth / 2 / pxPerUnit
    const hh = container.clientHeight / 2 / pxPerUnit
    const c = w2m(v.x, v.y)
    mmCtx.strokeStyle = 'rgba(140,170,255,0.9)'
    mmCtx.lineWidth = 1
    mmCtx.strokeRect(
      c.x - hw * mmScale,
      c.y - hh * mmScale,
      hw * 2 * mmScale,
      hh * 2 * mmScale,
    )
  }
  const mmLoop = () => {
    drawMinimap()
    requestAnimationFrame(mmLoop)
  }
  requestAnimationFrame(mmLoop)
}
