/* NodeInfo — the #info inspector panel, derived entirely from store
 * state (cohort wins over selection, matching the old last-writer
 * order since selectNode clears the cohort). */

import { useSyncExternalStore } from 'react'

import { getSnapshot, subscribe } from './state'
import { neighborText, nodeInfo } from './nodeInfo'

export function NodeInfo() {
  const snap = useSyncExternalStore(subscribe, getSnapshot)

  let text = ''
  if (snap.cohort.size > 0) {
    text =
      `${snap.cohort.size} nodes in cohort\n` +
      [...snap.cohort].map((id) => `#${id}`).join(' ')
  } else if (snap.selected !== null) {
    text =
      `selected #${snap.selected}` +
      `${snap.pathEnd !== null ? ` → #${snap.pathEnd}` : ''}\n` +
      `${neighborText(snap.selected)}\n` +
      nodeInfo(snap.selected)
  }

  return (
    <div
      id="info"
      style={{ display: text ? 'block' : 'none' }}
    >
      {text}
    </div>
  )
}
