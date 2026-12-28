/* Layout contract — regression guard for the pointer-events swallow
 * (c0f0369): the chrome overlay chain must let canvas pointer events
 * through everywhere except the interactive children. happy-dom can't
 * hit-test, so this asserts the CSS contract in src/styles/legacy.css
 * directly — if anyone drops pointer-events:none from an ancestor or
 * re-enables it on a wrapper, this fails before it ships. */

import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

// Strip CSS comments — they contain ';' and '}' which corrupt naive
// declaration-block parsing.
const html = readFileSync(
  fileURLToPath(new URL('../styles/legacy.css', import.meta.url)),
  'utf8',
).replace(/\/\*[\s\S]*?\*\//g, '')

/** All declaration blocks for an exact selector — several selectors
 * legitimately repeat (#panel styles are split across rules). */
function rules(selector: string): string[] {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const re = new RegExp(`${escaped}\\s*\\{([^}]*)\\}`, 'g')
  return [...html.matchAll(re)].map((m) => m[1])
}

function hasProp(selector: string, prop: string, value: string): boolean {
  const needle = `${prop}:${value}`.replace(/\s/g, '')
  return rules(selector).some((decls) => decls.replace(/\s/g, '').includes(needle))
}

describe('chrome overlay pointer-events contract', () => {
  it('#layout-mount and .layout-group are click-through', () => {
    // Regression: both defaulted to pointer-events:auto and swallowed
    // every canvas drag — elementFromPoint hit .layout-group, not canvas.
    expect(hasProp('#layout-mount', 'pointer-events', 'none')).toBe(true)
    expect(hasProp('.layout-group', 'pointer-events', 'none')).toBe(true)
  })

  it('.main-panel and .main-ctx are click-through', () => {
    expect(hasProp('.main-panel', 'pointer-events', 'none')).toBe(true)
    expect(hasProp('.main-ctx', 'pointer-events', 'none')).toBe(true)
  })

  it('interactive children re-enable pointer events', () => {
    expect(hasProp('.main-ctx > *', 'pointer-events', 'auto')).toBe(true)
    expect(hasProp('#panel', 'pointer-events', 'auto')).toBe(true)
    expect(hasProp('.rail-handle', 'pointer-events', 'auto')).toBe(true)
  })
})

describe('panel-anchored positioning', () => {
  it('workspace cards are absolute inside .main-ctx, not fixed to viewport', () => {
    // If these go back to position:fixed they escape the resizable
    // panel and the rail resize stops reaching them.
    for (const sel of ['#cypher', '#workspace', '#info']) {
      expect(hasProp(sel, 'position', 'absolute')).toBe(true)
    }
  })

  it('.main-ctx is the positioning context', () => {
    expect(hasProp('.main-ctx', 'position', 'relative')).toBe(true)
  })

  it('no --rail-w var or #rail-handle remains (PanelGroup owns geometry)', () => {
    expect(html).not.toContain('--rail-w')
    expect(html).not.toContain('id="rail-handle"')
    expect(html).not.toContain('#rail-handle')
  })
})
