/* Layout contract — regression guard for the pointer-events swallow
 * (c0f0369): the chrome overlay chain must let canvas pointer events
 * through everywhere except the interactive children. happy-dom can't
 * hit-test and Tailwind utilities aren't in any stylesheet vitest can
 * read, so this asserts the contract in two places: rules still in
 * src/styles/legacy.css, and utility classes in LayoutIsland.tsx
 * (Phase 3 migrated the PanelGroup/Panel chrome off legacy CSS). */

import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const read = (rel: string) =>
  readFileSync(fileURLToPath(new URL(rel, import.meta.url)), 'utf8')

// Strip CSS comments — they contain ';' and '}' which corrupt naive
// declaration-block parsing.
const css = read('../styles/legacy.css').replace(/\/\*[\s\S]*?\*\//g, '')
const layoutIsland = read('./LayoutIsland.tsx')

/** All declaration blocks for an exact selector — several selectors
 * legitimately repeat (#panel styles are split across rules). */
function rules(selector: string): string[] {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const re = new RegExp(`${escaped}\\s*\\{([^}]*)\\}`, 'g')
  return [...css.matchAll(re)].map((m) => m[1])
}

function hasProp(selector: string, prop: string, value: string): boolean {
  const needle = `${prop}:${value}`.replace(/\s/g, '')
  return rules(selector).some((decls) => decls.replace(/\s/g, '').includes(needle))
}

/** The PanelGroup/Panel chrome migrated to Tailwind utilities — assert
 * the exact className fragments so a dropped utility fails here. */
function hasClass(fragment: string): void {
  expect(layoutIsland).toContain(fragment)
}

describe('chrome overlay pointer-events contract', () => {
  it('#layout-mount is click-through (legacy.css shell rule)', () => {
    // Regression: it defaulted to pointer-events:auto and swallowed
    // every canvas drag — elementFromPoint hit the overlay, not canvas.
    expect(hasProp('#layout-mount', 'pointer-events', 'none')).toBe(true)
  })

  it('.layout-group is click-through (LayoutIsland utilities)', () => {
    hasClass('layout-group h-full w-full pointer-events-none')
  })

  it('.main-panel and .main-ctx are click-through (LayoutIsland utilities)', () => {
    hasClass('main-panel min-w-0 pointer-events-none')
    hasClass('main-ctx relative h-full w-full pointer-events-none [&>*]:pointer-events-auto')
  })

  it('interactive children re-enable pointer events', () => {
    // [&>*]:pointer-events-auto on .main-ctx covers #workspace/#cypher/
    // #info-mount; #panel and .rail-handle carry their own utilities.
    hasClass('[&>*]:pointer-events-auto')
    hasClass('className="pointer-events-auto"')
    hasClass('rail-handle pointer-events-auto')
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
    hasClass('main-ctx relative h-full w-full pointer-events-none')
  })

  it('no --rail-w var or #rail-handle remains (PanelGroup owns geometry)', () => {
    expect(css).not.toContain('--rail-w')
    expect(css).not.toContain('id="rail-handle"')
    expect(css).not.toContain('#rail-handle')
  })
})
