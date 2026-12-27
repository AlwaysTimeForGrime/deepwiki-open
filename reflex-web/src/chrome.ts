/* Chrome sync — keeps the imperative status surfaces (#cy-stat inside
 * the cypher drawer, #scene-badge on the canvas) in step with the store.
 * The React panel subscribes on its own; these two nodes live outside
 * #panel so they need a store subscription of their own. Imported for
 * side effect by spike.ts. */

import { scene, sceneStatus, subscribe } from './state'

const cyStat = document.getElementById('cy-stat') as HTMLSpanElement
const sceneBadge = document.getElementById('scene-badge') as HTMLDivElement

function sync() {
  cyStat.textContent = sceneStatus()
  const active =
    scene.scene.size > 0 ||
    scene.highlighted.size > 0 ||
    scene.pinned.size > 0 ||
    scene.hidden.size > 0
  sceneBadge.textContent = sceneStatus()
  sceneBadge.style.display = active ? 'block' : 'none'
}

subscribe(sync)
sync()
