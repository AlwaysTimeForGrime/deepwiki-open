/* Zero-dependency exports — query results (JSON/CSV) and a PNG snapshot
 * of the live WebGL canvas. Native Blob/URL APIs only. */

import { format } from 'date-fns'
import { toast } from 'sonner'

import { viewer } from '../core/state'
import { deepParseJson, type CypherResponse } from './cypher'

function stamp(): string {
  return format(new Date(), "yyyy-MM-dd'T'HH-mm-ss")
}

export function downloadBlob(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

function cellText(v: unknown): string {
  if (v === null || v === undefined) return ''
  if (typeof v === 'object') return JSON.stringify(deepParseJson(v))
  return String(deepParseJson(v))
}

/** RFC 4180: quote fields containing comma, quote, CR or LF. */
function csvField(s: string): string {
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}

export function resultsToCsv(r: CypherResponse): string {
  const head = r.columns.map(csvField).join(',')
  const lines = r.rows.map((row) => row.map((cell) => csvField(cellText(cell))).join(','))
  return [head, ...lines].join('\r\n')
}

export function exportResultsJson(r: CypherResponse) {
  const parsed = deepParseJson(r)
  downloadBlob(
    `reflex-query-${stamp()}.json`,
    new Blob([JSON.stringify(parsed, null, 2)], {
      type: 'application/json',
    }),
  )
  toast.success(`exported ${r.rows.length} rows as JSON`)
}

export function exportResultsCsv(r: CypherResponse) {
  downloadBlob(`reflex-query-${stamp()}.csv`, new Blob([resultsToCsv(r)], { type: 'text/csv' }))
  toast.success(`exported ${r.rows.length} rows as CSV`)
}

/** Capture the deck.gl canvas. redraw() schedules a fresh frame; two
 *  rAFs later the drawing buffer still holds this frame's pixels. */
export async function snapshotPng(): Promise<void> {
  const canvas = document.querySelector<HTMLCanvasElement>('#graph canvas')
  if (!canvas || !viewer) {
    toast.error('snapshot: canvas not ready')
    return
  }
  viewer.redraw()
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
  try {
    const blob = await new Promise<Blob | null>((res) => canvas.toBlob(res, 'image/png'))
    if (!blob) throw new Error('toBlob returned null')
    downloadBlob(`reflex-snapshot-${stamp()}.png`, blob)
    toast.success('snapshot exported as PNG')
  } catch {
    toast.error('snapshot failed — canvas read blocked')
  }
}
