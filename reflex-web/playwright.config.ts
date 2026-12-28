import { defineConfig } from '@playwright/test'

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
