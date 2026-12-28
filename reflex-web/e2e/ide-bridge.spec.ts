import { readFileSync } from 'node:fs'
import * as http from 'node:http'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

/* Browser -> VSCodium loopback bridge e2e: boots the viewer with
 * `?ideBridge=http://127.0.0.1:<port>`, selects a node with a path,
 * clicks NodeInfo's `Editor` link, and verifies real cross-origin CORS
 * preflight + `POST /open` delivery with zero `vscode://` navigation. */

interface GraphFixtureNode {
  path?: string
  line_number?: number
}

const graphJson = JSON.parse(
  readFileSync(fileURLToPath(new URL('../public/graph.json', import.meta.url)), 'utf8'),
) as { meta: { artifactId: string }; nodes: GraphFixtureNode[] }

test('Editor link in NodeInfo POSTs /open to the loopback IDE bridge without navigating', async ({
  page,
}) => {
  const targetIndex = graphJson.nodes.findIndex(
    (n) => typeof n.path === 'string' && n.path.length > 0,
  )
  expect(targetIndex).toBeGreaterThanOrEqual(0)
  const expectedNode = graphJson.nodes[targetIndex]!

  const received: Array<{ path?: string; line?: number }> = []
  const server = http.createServer((req, res) => {
    const origin = req.headers.origin
    if (origin) {
      res.setHeader('Access-Control-Allow-Origin', origin)
      res.setHeader('Vary', 'Origin')
      res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
      res.setHeader('Access-Control-Allow-Headers', 'Content-Type')
    }
    if (req.method === 'OPTIONS') {
      res.statusCode = 204
      res.end()
      return
    }
    if (req.method === 'POST' && req.url === '/open') {
      const chunks: Buffer[] = []
      req.on('data', (chunk: Buffer) => chunks.push(chunk))
      req.on('end', () => {
        received.push(
          JSON.parse(Buffer.concat(chunks).toString('utf8')) as { path?: string; line?: number },
        )
        res.statusCode = 200
        res.setHeader('Content-Type', 'application/json')
        res.end(JSON.stringify({ ok: true }))
      })
      return
    }
    res.statusCode = 404
    res.end()
  })

  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()))
  const address = server.address()
  if (typeof address !== 'object' || address === null) {
    server.close()
    throw new Error('expected bound loopback bridge port')
  }
  const bridgeUrl = `http://127.0.0.1:${address.port}`

  try {
    await page.route('**/svc/health', (route) =>
      route.fulfill({ json: { artifactId: graphJson.meta.artifactId } }),
    )
    await page.goto(`/?ideBridge=${encodeURIComponent(bridgeUrl)}`)
    await page.locator('#panel .tabbar').first().waitFor({ timeout: 30_000 })
    await page.waitForFunction(
      () => (window as unknown as { __setSelected?: unknown }).__setSelected !== undefined,
      undefined,
      {
        timeout: 30_000,
      },
    )

    await page.evaluate((idx) => {
      ;(window as unknown as { __setSelected: (id: number) => void }).__setSelected(idx)
    }, targetIndex)

    const editorLink = page.locator('#info .ni-link')
    await expect(editorLink).toBeVisible({ timeout: 5_000 })
    await editorLink.click()

    await expect.poll(() => received.length, { timeout: 5_000 }).toBe(1)
    expect(received[0]?.path).toBe(expectedNode.path)
    expect(page.url()).toContain('ideBridge=')
  } finally {
    server.closeAllConnections()
    await new Promise<void>((resolve) => server.close(() => resolve()))
  }
})

test('Viewer boots with ?svc= loopback URL, probes cross-origin /health, and connects #svcrow', async ({
  page,
}) => {
  const healthOrigins: string[] = []
  const svcServer = http.createServer((req, res) => {
    const origin = req.headers.origin
    if (origin) {
      res.setHeader('Access-Control-Allow-Origin', origin)
      res.setHeader('Vary', 'Origin')
      res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
      res.setHeader('Access-Control-Allow-Headers', 'Content-Type')
    }
    if (req.method === 'OPTIONS') {
      res.statusCode = 204
      res.end()
      return
    }
    if (req.method === 'GET' && req.url?.startsWith('/health')) {
      if (origin) healthOrigins.push(origin)
      res.statusCode = 200
      res.setHeader('Content-Type', 'application/json')
      res.end(JSON.stringify({ artifactId: graphJson.meta.artifactId }))
      return
    }
    res.statusCode = 404
    res.end()
  })

  await new Promise<void>((resolve) => svcServer.listen(0, '127.0.0.1', () => resolve()))
  const address = svcServer.address()
  if (typeof address !== 'object' || address === null) {
    svcServer.close()
    throw new Error('expected bound loopback svc port')
  }
  const svcUrl = `http://127.0.0.1:${address.port}`

  try {
    await page.goto(`/?svc=${encodeURIComponent(svcUrl)}`)
    await page.locator('#svcrow').waitFor({ timeout: 30_000 })
    await expect(page.locator('#svcrow')).toHaveText('Graph service connected', {
      timeout: 10_000,
    })
    expect(healthOrigins.length).toBeGreaterThanOrEqual(1)
  } finally {
    svcServer.closeAllConnections()
    await new Promise<void>((resolve) => svcServer.close(() => resolve()))
  }
})
