import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

/* Visual baseline captures — NOT pixel-diff gates. These PNGs are a
 * human-diffable reference for the styling migration
 * (TAILWIND-V4-PLAN.md Phase 0): when legacy.css rules move to
 * utilities/Astryx, diff the new capture against the committed one.
 * Geometry and hit-target assertions stay in smoke/cypher specs. */

const graphJson = JSON.parse(
  readFileSync(fileURLToPath(new URL('../public/graph.json', import.meta.url)), 'utf8'),
) as { meta: { artifactId: string } }

const OUT = fileURLToPath(new URL('./__screenshots__/', import.meta.url))

const CYTHER_RESPONSE = {
  columns: ['name', 'degree'],
  rows: [
    ['alpha', 3],
    ['beta', 7],
  ],
  nodeKeys: [],
  edgeKeys: [],
  elapsedMs: 4.2,
  truncated: false,
  truncatedBy: null,
}

async function mockSvc(page: Page) {
  await page.route('**/svc/health', (route) =>
    route.fulfill({ json: { artifactId: graphJson.meta.artifactId } }),
  )
  await page.route('**/svc/cypher**', (route) => route.fulfill({ json: CYTHER_RESPONSE }))
}

test('capture styling baselines', async ({ page }) => {
  await mockSvc(page)
  await page.goto('/')
  await page.waitForSelector('canvas', { timeout: 30_000 })
  await page.locator('#cypher .cy-head').first().waitFor({ timeout: 15_000 })
  await page.waitForTimeout(600)
  await page.screenshot({ path: `${OUT}graph.png` })

  // drawer defaults closed — open, run the mocked query, then visit
  // each workspace view so Table/JSON chrome is captured too
  const query = page.locator('#cy-query')
  if (!(await query.isVisible())) await page.locator('.cy-head').click()
  await expect(query).toBeVisible({ timeout: 5_000 })
  await query.fill('MATCH (n) RETURN n.name AS name')
  await query.press('Control+Enter')
  await expect(page.locator('.cy-tel')).toContainText('4ms', { timeout: 10_000 })

  await page.locator('#cy-views button', { hasText: 'Table' }).click()
  await page.waitForTimeout(400)
  await page.screenshot({ path: `${OUT}table.png` })

  await page.locator('#cy-views button', { hasText: 'JSON' }).click()
  await page.waitForTimeout(400)
  await page.screenshot({ path: `${OUT}json.png` })

  await page.locator('#cy-views button', { hasText: 'Graph' }).click()
  await page.keyboard.press('Control+k')
  await expect(page.locator('#palette input')).toBeVisible({ timeout: 5_000 })
  await page.screenshot({ path: `${OUT}palette.png` })
})
