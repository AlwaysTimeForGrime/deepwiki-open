/* SceneBadge — the persistent compact scene pill on the canvas,
 * derived from store state (was chrome.ts's imperative sync). */

import { useSyncExternalStore } from 'react'

import { getSnapshot, scene, sceneStatus, subscribe } from './state'

export function SceneBadge() {
  useSyncExternalStore(subscribe, getSnapshot)
  const active =
    scene.scene.size > 0 ||
    scene.highlighted.size > 0 ||
    scene.pinned.size > 0 ||
    scene.hidden.size > 0
  return (
    <div
      id="scene-badge"
      style={{ display: active ? 'block' : 'none' }}
    >
      {sceneStatus()}
    </div>
  )
}
