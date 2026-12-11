/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import { svelte } from '@sveltejs/vite-plugin-svelte'
import { VitePWA } from 'vite-plugin-pwa'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    svelte(),
    VitePWA({
      registerType: 'autoUpdate',
      injectRegister: 'auto',
      includeAssets: [
        'favicon.svg',
        'apple-touch-icon.png',
        'burton-seal.png',
        'pwa-192.png',
        'pwa-512.png',
        'pwa-maskable-512.png',
      ],
      manifest: {
        name: 'Explore Burton',
        short_name: 'Explore Burton',
        description:
          'Find businesses, government facilities, and services in the City of Burton, Michigan.',
        theme_color: '#2c57a0',
        background_color: '#ffffff',
        display: 'standalone',
        start_url: '/',
        scope: '/',
        categories: ['government', 'navigation', 'utilities'],
        icons: [
          { src: 'pwa-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
          { src: 'pwa-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
          { src: 'pwa-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
      },
      workbox: {
        // Precache the app shell (hashed JS/CSS/HTML + small static assets). The
        // content hash busts each on deploy. Data + tiles are runtime-cached below.
        globPatterns: ['**/*.{js,css,html,svg,woff2}'],
        navigateFallback: '/index.html',
        // The internal mirror also hosts the static review page under /review/ (not
        // part of this build). Without this, an installed worker answers that
        // navigation with the app shell and the review page never loads.
        navigateFallbackDenylist: [/^\/review(\/|$)/],
        runtimeCaching: [
          {
            // Committed data (every same-origin .json/.geojson: core data, overlays,
            // info-* panels, guide, alerts, ...): prefer fresh so a pipeline re-run
            // shows up, fall back to cache offline. Matching by extension instead of
            // a filename allowlist so new overlays/panels are cached automatically.
            urlPattern: ({ url, sameOrigin }) =>
              sameOrigin && /\.(geo)?json$/.test(url.pathname),
            handler: 'NetworkFirst',
            options: {
              cacheName: 'burton-data',
              networkTimeoutSeconds: 4,
              // Comfortably above the ~30 data files shipped today so LRU eviction
              // can't silently drop core map data in favor of dashboard panels.
              expiration: { maxEntries: 80, maxAgeSeconds: 60 * 60 * 24 * 30 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
          {
            // Facility & guide photos: cache-first with bounded LRU so offline
            // viewing works without bloating the initial precache.
            urlPattern: ({ url, sameOrigin }) =>
              sameOrigin && /^\/photos\/.+\.webp$/i.test(url.pathname),
            handler: 'CacheFirst',
            options: {
              cacheName: 'burton-photos',
              expiration: { maxEntries: 60, maxAgeSeconds: 60 * 60 * 24 * 30 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
          {
            // Basemap + reference tiles (Michigan imagery + Esri overlays): cache-first
            // with a cap so recently-viewed areas work offline -- never cache the world.
            urlPattern: ({ url }) =>
              /(imagery\.michigan\.gov|arcgisonline\.com)$/.test(url.hostname),
            handler: 'CacheFirst',
            options: {
              cacheName: 'burton-tiles',
              expiration: { maxEntries: 600, maxAgeSeconds: 60 * 60 * 24 * 14 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
        ],
      },
      devOptions: { enabled: false },
    }),
  ],
  build: {
    rollupOptions: {
      output: {
        // Split rarely-changing vendor code into its own chunks so an app-code
        // change doesn't bust the browser cache for leaflet/minisearch too.
        manualChunks(id: string) {
          if (id.includes('node_modules/leaflet')) return 'leaflet'; // + markercluster
          if (id.includes('node_modules/minisearch')) return 'minisearch';
        },
      },
    },
  },
  test: {
    // filter.ts / templates.ts are pure logic - no DOM needed
    environment: 'node',
    include: ['test/**/*.test.ts'],
  },
})
