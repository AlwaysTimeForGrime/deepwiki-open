import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { configDefaults } from 'vitest/config'
import tsrxReact from '@tsrx/vite-plugin-react'
import { unplugin as stylex } from '@stylexjs/unplugin'
import tailwindcss from '@tailwindcss/vite'
import { VitePWA } from 'vite-plugin-pwa'
import { fileURLToPath } from 'node:url'

const gpuGraphDist = (p: string) =>
  fileURLToPath(new URL(`./vendor/gpu-graph/dist/src/${p}`, import.meta.url))

const serviceProxy = {
  '^/svc/': {
    target: 'http://127.0.0.1:5300',
    changeOrigin: true,
    rewrite: (path: string) => path.slice('/svc'.length),
  },
}

// https://vite.dev/config/
export default defineConfig({
  resolve: {
    alias: [
      {
        find: /^@lodge-labs\/gpu-graph\/layout$/,
        replacement: gpuGraphDist('layout/index.js'),
      },
      {
        find: /^@lodge-labs\/gpu-graph\/node$/,
        replacement: gpuGraphDist('node.js'),
      },
      {
        find: /^@lodge-labs\/gpu-graph$/,
        replacement: gpuGraphDist('index.js'),
      },
    ],
  },
  plugins: [
    // Dormant until a *.styles.ts imports @stylexjs/stylex — the plugin
    // gates on that import, so nothing else pays the Babel cost. The
    // anchor MUST be a layer that's safe to declare first: the stylex
    // virtual stylesheet emits `@layer <anchor>;` before everything
    // else, and first declaration fixes a layer's cascade position.
    // 'legacy' was the wrong anchor — it pinned hand CSS below
    // Tailwind's preflight, killing every legacy border/margin/padding.
    // 'theme' is token-only, so weakest-position is harmless.
    stylex.vite({
      useCSSLayers: { before: ['theme'], prefix: 'stylex' },
      runtimeInjection: false,
    }),
    tailwindcss(),
    // Workbox runtime cache for the graph pair: NetworkFirst revalidates
    // every boot (fresh artifact wins), falls back to Cache Storage when
    // the service is unreachable, and expires entries itself. Pair
    // integrity is still enforced page-side by matchesBinaryGraph.
    VitePWA({
      registerType: 'autoUpdate',
      injectRegister: 'auto',
      manifest: false,
      devOptions: { enabled: true },
      workbox: {
        runtimeCaching: [
          {
            urlPattern: /\/graph\.(json|ggraph)$/,
            handler: 'NetworkFirst',
            options: {
              cacheName: 'graph-snapshot',
              networkTimeoutSeconds: 10,
              expiration: { maxEntries: 4, maxAgeSeconds: 24 * 60 * 60 },
            },
          },
        ],
      },
    }),
    react(),
    tsrxReact(),
    {
      name: 'preview-auto-reload',
      apply: 'build',
      transformIndexHtml() {
        return [
          {
            tag: 'script',
            injectTo: 'head',
            children: `setInterval(async()=>{try{const t=await(await fetch(location.pathname,{cache:'no-store'})).text();const m=t.match(/assets\\/index-[\\w-]+\\.js/);const c=document.querySelector('script[src*="/assets/"]');if(m&&c&&!c.src.includes(m[0]))location.reload()}catch(e){}},2000)`,
          },
        ]
      },
    },
  ],
  server: { port: 5199, strictPort: true, cors: false, proxy: serviceProxy },
  preview: { port: 5198, strictPort: true, cors: false, proxy: serviceProxy },
  test: {
    // scripts/*.test.mjs are node:test files; e2e/*.spec.ts is Playwright
    exclude: [...configDefaults.exclude, 'scripts/**', 'e2e/**'],
  },
})
