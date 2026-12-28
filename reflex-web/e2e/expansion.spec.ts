import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

/* Expansion overlay invariants — the 795-neighbor regression:
 * overlay labels are never decluttered by the vendor, so the client
 * must cap them; and the SCENE badge must surface the transient
 * "+N expanded" count instead of looking stale at the scene size.
 * /svc is mocked via page.route (health must echo the real artifactId
 * or the service latches 'down' and expansion early-returns). */

const graphJson = JSON.parse(
  readFileSync(fileURLToPath(new URL('../public/graph.json', import.meta.url)), 'utf8'),
) as { meta: { artifactId: string }; nodes: { key: string; nodeKey: string }[] }

const NEIGHBORS = 795

test('2-hop-scale expansion caps overlay labels and syncs the scene badge', async ({ page }) => {
  // real nodeKeys so nodeKeyToIndex resolves them; deterministic spread
  // across the whole file — a contiguous slice can land entirely in the
  // hidden "shelf" region and get filtered to zero visible nodes
  const neighbors = graphJson.nodes
    .filter((_, i) => i % 11 === 0)
    .slice(0, NEIGHBORS)
    .map((n, i) => ({
      nodeKey: n.nodeKey,
      viz_x: (i % 40) * 30,
      viz_y: Math.floor(i / 40) * 30,
      label: `neighbor-${i}`,
    }))
  const centerKey = graphJson.nodes[0].nodeKey

  await page.route('**/svc/health', (route) =>
    route.fulfill({ json: { artifactId: graphJson.meta.artifactId } }),
  )
  await page.route('**/svc/neighbors**', (route) => {
    const center = new URL(route.request().url()).searchParams.get('nodeKey') ?? centerKey
    return route.fulfill({
      json: { center, nodes: neighbors, edges: [] },
    })
  })

  await page.goto('/')
  await page.locator('#panel .tabbar').first().waitFor({ timeout: 30_000 })
  // svc probe is async — wait for the connected state before expanding
  await page.waitForFunction(() => (window as any).__viewer !== undefined, undefined, {
    timeout: 30_000,
  })
  await page.waitForTimeout(800) // let the health probe resolve to 'ok'

  // select the top-pagerank hub (key 4686 in the fixture graph) — its
  // neighborhood is large enough that visible neighbors > 0
  await page.evaluate(() => (window as any).__setSelected?.(4686))
  const btn = page.locator('button.expand-btn')
  await expect(btn).toBeEnabled({ timeout: 5_000 })
  await btn.click()

  // expansion lands → __expansion mirror + store badge update
  await page.waitForFunction(
    () => ((window as any).__expansion?.points.length ?? 0) > 0,
    undefined,
    { timeout: 10_000 },
  )
  const stats = await page.evaluate(() => {
    const pts = (window as any).__expansion?.points ?? []
    return {
      total: pts.length,
      labeled: pts.filter((p: { label?: string }) => p.label).length,
    }
  })
  expect(stats.total).toBeGreaterThan(100)
  // the cap: labels stay bounded regardless of expansion size
  expect(stats.labeled).toBeLessThanOrEqual(48)
  expect(stats.labeled).toBeGreaterThan(0)

  // scene badge surfaces the transient count next to the scene size —
  // .sc-count only renders while the Scenes tab is active
  await page.locator('#panel .tab', { hasText: 'Scenes' }).click()
  const badge = page.locator('.sc-count')
  await expect(badge).toContainText(`+${stats.total} expanded`, { timeout: 5_000 })
})
