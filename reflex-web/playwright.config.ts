import { existsSync, readdirSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { defineConfig } from '@playwright/test'

/* Prefer the newest Chromium build in the local puppeteer cache (canary
 * channel lands there via `browsers install chrome@canary`) so e2e tracks
 * engine freshness; fall back to Playwright's bundled chromium elsewhere
 * (CI, fresh machines). REFLEX_E2E_CHROME overrides everything. */
function chromeExecutable(): string | undefined {
  if (process.env.REFLEX_E2E_CHROME) return process.env.REFLEX_E2E_CHROME
  const cache = join(homedir(), '.cache', 'puppeteer', 'chrome')
  const builds = existsSync(cache)
    ? readdirSync(cache)
        .filter((d) => /^(win64|linux64|mac_arm64|mac_x64)-\d/.test(d))
        .sort()
        .reverse()
    : []
  for (const b of builds) {
    const exe = [
      join(cache, b, 'chrome-win64', 'chrome.exe'),
      join(cache, b, 'chrome-linux64', 'chrome'),
      join(
        cache,
        b,
        'chrome-mac-arm64',
        'Google Chrome for Testing.app',
        'Contents',
        'MacOS',
        'Google Chrome for Testing',
      ),
      join(cache, b, 'chrome-mac', 'Chromium.app', 'Contents', 'MacOS', 'Chromium'),
    ].find(existsSync)
    if (exe) return exe
  }
  return undefined
}

/* E2E runs the real dev server + real Chromium — the only tier that can
 * catch overlay/pointer-event regressions, z-index blockers, and dead
 * canvas drag handlers (happy-dom can't hit-test or rasterize WebGL).
 * Serial workers: one vite dev server, one GPU context. */
export default defineConfig({
  testDir: './e2e',
  timeout: 45_000,
  retries: 0,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: 'http://localhost:5199',
    viewport: { width: 1600, height: 1000 },
  },
  projects: [
    {
      name: 'chromium',
      use: {
        browserName: 'chromium',
        launchOptions: {
          ...(chromeExecutable() ? { executablePath: chromeExecutable() } : {}),
          args: ['--enable-unsafe-swiftshader'], // software WebGL fallback
        },
      },
    },
  ],
  webServer: {
    command: 'npm run dev',
    url: 'http://localhost:5199',
    reuseExistingServer: true,
    timeout: 60_000,
  },
})
