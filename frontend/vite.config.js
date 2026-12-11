import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    // Dev servers are reached through a dynamic preview hostname (and sandboxes
    // front them with their own domain), so Vite's host allowlist must not reject
    // them. This only affects `vite dev`; it is not part of the production build.
    allowedHosts: true,
    // The app calls same-origin `/api/...`. In production FastAPI serves both the
    // SPA and the API; in dev Vite has to forward those calls to the backend.
    proxy: {
      // `/health` is a separate top-level endpoint (the API client reads it from
      // the page origin), so it needs its own rule: without one Vite answers with
      // index.html and the UI reports a missing backend.
      '/api': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/health': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
