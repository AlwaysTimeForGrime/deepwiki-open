import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

/* Cypher drawer against a mocked /svc — Playwright's page.route is the
 * e2e-tier equivalent of MSW (the dev server proxies /svc to :5300,
 * which isn't guaranteed to run). Pins the full path: textarea →
 * Ctrl+Enter → POST → schema-validated response → telemetry render.
 * /svc/health must echo the real artifactId or the service latches
 * 'down' and the drawer refuses to query. */

const graphJson = JSON.parse(
  readFileSync(fileURLToPath(new URL('../public/graph.json', import.meta.url)), 'utf8'),
) as { meta: { artifactId: string } }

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

test('cypher query round-trips through the mocked service', async ({ page }) => {
  let sawArtifact: string | null = null
  let sawQuery = ''
  await page.route('**/svc/health', (route) =>
    route.fulfill({ json: { artifactId: graphJson.meta.artifactId } }),
  )
  await page.route('**/svc/cypher**', async (route) => {
    sawArtifact = new URL(route.request().url()).searchParams.get('artifact')
    sawQuery = route.request().postData() ?? ''
    await route.fulfill({ json: CYTHER_RESPONSE })
  })

  await page.goto('/')
  await page.locator('#panel .tabbar').first().waitFor({ timeout: 30_000 })
  await page.waitForTimeout(500)

  // drawer defaults closed (prefs.drawerOpen) — open it via the head
  const query = page.locator('#cy-query')
  if (!(await query.isVisible())) await page.locator('.cy-head').click()
  await expect(query).toBeVisible({ timeout: 5_000 })

  await query.fill('MATCH (n) RETURN n.name AS name')
  await query.press('Control+Enter')

  // telemetry line renders once results land
  const tel = page.locator('.cy-tel')
  await expect(tel).toBeVisible({ timeout: 10_000 })
  await expect(tel).toContainText('4ms') // elapsedMs from the mock
  expect(sawArtifact).toBeTruthy()
  expect(sawQuery).toContain('MATCH (n)')
})
