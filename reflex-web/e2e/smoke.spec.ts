import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

/* Canvas smoke — the regression suite for the chrome-overlay layer.
 * Every test here maps to a bug that shipped unguarded: the
 * pointer-events swallow (c0f0369), dead canvas hit targets, and
 * overlay chrome that must stay interactive while gaps stay
 * click-through. /svc/health is mocked so the probe resolves 'ok'
 * without a live service — an unmocked 502 logs a console error that
 * the zero-error assertions would (correctly) flag. */

const graphJson = JSON.parse(
  readFileSync(fileURLToPath(new URL('../public/graph.json', import.meta.url)), 'utf8'),
) as { meta: { artifactId: string } }

async function boot(page: Page) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  await page.route('**/svc/health', (route) =>
    route.fulfill({ json: { artifactId: graphJson.meta.artifactId } }),
  )
  await page.goto('/')
  // deck.gl overlay canvas — the graph must actually rasterize
  await page.waitForSelector('canvas', { timeout: 30_000 })
  // chrome islands mount async after first paint — wait for a real
  // interactive element so keyboard tests don't race React mount
  await page.locator('#cypher .cy-head').first().waitFor({ timeout: 15_000 })
  // tinykeys subscriptions live in useEffect — one tick past mount
  await page.waitForTimeout(400)
  return errors
}

const CENTER_HIT = `(() => {
  const el = document.elementFromPoint(innerWidth / 2, innerHeight / 2)
  return el ? el.tagName + '#' + (el.id || el.className) : 'none'
})()`

test.describe('canvas hit-testing', () => {
  test('canvas center is the topmost hit target (no overlay swallow)', async ({ page }) => {
    const errors = await boot(page)
    // THE c0f0369 regression: .layout-group used to answer this with a
    // DIV, eating every pan/drag before it reached the canvas.
    const hit = await page.evaluate(CENTER_HIT)
    expect(hit).toMatch(/^CANVAS/)
    expect(errors).toEqual([])
  })

  test('dragging the canvas center pans without errors and keeps hit target', async ({ page }) => {
    const errors = await boot(page)
    const cx = 800
    const cy = 500
    await page.mouse.move(cx, cy)
    await page.mouse.down()
    await page.mouse.move(cx + 120, cy + 60, { steps: 8 })
    await page.mouse.up()
    const hit = await page.evaluate(CENTER_HIT)
    expect(hit).toMatch(/^CANVAS/)
    expect(errors).toEqual([])
  })

  test('chrome cards still capture their own pointer events', async ({ page }) => {
    await boot(page)
    // the cypher drawer header must be hittable — if .main-ctx>* loses
    // pointer-events:auto the whole card goes dead
    const card = page.locator('#cypher .cy-head').first()
    await expect(card).toBeVisible()
    const box = await card.boundingBox()
    expect(box).not.toBeNull()
    const hit = await page.evaluate(
      ([x, y]) => {
        const el = document.elementFromPoint(x, y)
        return el ? el.tagName + '.' + String(el.className).split(' ')[0] : 'none'
      },
      [box!.x + box!.width / 2, box!.y + box!.height / 2],
    )
    expect(hit).not.toMatch(/^CANVAS/)
  })
})

test.describe('chrome interactions', () => {
  test('Ctrl+K opens the command palette, filters, Escape closes', async ({ page }) => {
    await boot(page)
    await page.keyboard.press('Control+k')
    const input = page.locator('#palette input')
    await expect(input).toBeVisible({ timeout: 5_000 })
    await input.fill('undo')
    await page.keyboard.press('Escape')
    await expect(input).toBeHidden({ timeout: 5_000 })
  })

  test('Shift+? opens the help dialog, Escape closes', async ({ page }) => {
    await boot(page)
    // CDP Shift+/ reports e.key='/' not '?' — press the translated key
    await page.keyboard.press('?')
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 5_000 })
    await expect(dialog).toContainText('Keyboard shortcuts')
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden({ timeout: 5_000 })
  })

  test('rail holds a fixed px width across window resizes and reload', async ({ page }) => {
    await boot(page)
    const width = () => page.locator('#panel').evaluate((el) => el.getBoundingClientRect().width)
    const w0 = await width()
    expect(w0).toBeGreaterThan(200)
    expect(w0).toBeLessThan(320) // ~280px default, not %-of-viewport

    // PanelGroup stores percentages — without px re-anchoring the rail
    // scales with the window (the twice-shipped width regression)
    await page.setViewportSize({ width: 1200, height: 900 })
    await page.waitForTimeout(300)
    expect(await width()).toBeGreaterThan(w0 - 30)
    expect(await width()).toBeLessThan(w0 + 30)

    await page.setViewportSize({ width: 2560, height: 1440 })
    await page.waitForTimeout(300)
    expect(await width()).toBeGreaterThan(w0 - 30)
    expect(await width()).toBeLessThan(w0 + 30)

    await page.reload()
    await page.locator('#panel').waitFor({ timeout: 30_000 })
    await page.waitForTimeout(400)
    expect(await width()).toBeGreaterThan(w0 - 30)
    expect(await width()).toBeLessThan(w0 + 30)
  })

  test('hover tip never overlaps the cypher drawer', async ({ page }) => {
    await boot(page)
    // regression: explore.ts cached #cypher at module load (null — the
    // island mounts later), so the tip fell back to bottom:48px and
    // painted over the drawer. Sweep until a node hover shows the tip.
    let checked = false
    for (const [x, y] of [
      [600, 500],
      [700, 450],
      [800, 500],
      [500, 550],
      [900, 450],
      [650, 600],
    ] as const) {
      await page.mouse.move(x, y)
      await page.waitForTimeout(600)
      const st = await page.evaluate(() => {
        const tip = document.getElementById('tip') as HTMLElement
        if (tip.style.display !== 'block') return null
        const t = tip.getBoundingClientRect()
        const cy = document.getElementById('cypher')!.getBoundingClientRect()
        return { tipBottom: t.bottom, cyTop: cy.top }
      })
      if (st) {
        checked = true
        expect(st.tipBottom).toBeLessThanOrEqual(st.cyTop)
        break
      }
    }
    expect(checked, 'hover tip never appeared — node sweep missed').toBe(true)
  })

  test('rail resize handle drags the panel wider', async ({ page }) => {
    await boot(page)
    const handle = page.locator('.rail-handle')
    await expect(handle).toBeVisible()
    const panel = page.locator('#panel')
    const before = (await panel.boundingBox())!.width
    const hb = (await handle.boundingBox())!
    await page.mouse.move(hb.x + hb.width / 2, hb.y + hb.height / 2)
    await page.mouse.down()
    await page.mouse.move(hb.x + 120, hb.y + hb.height / 2, { steps: 6 })
    await page.mouse.up()
    const after = (await panel.boundingBox())!.width
    expect(after).toBeGreaterThan(before + 60)
  })
})
