# ReRun dashboard

React 19 + Vite single-page app for the ReRun backend. Everything rendered here
comes from the API — there are no fixtures, mock statistics or simulated
progress bars.

## Run it

```bash
npm install
npm run dev        # http://localhost:5173, proxies /api to localhost:8000
```

Start the backend first (`python run.py` from the repository root). The Vite dev
server proxies `/api/*` to `http://127.0.0.1:8000` (override with
`VITE_API_TARGET`).

For a production build, `npm run build` writes `frontend/dist`, which FastAPI
serves at `/` automatically. Or host the UI separately and point it at an API:

```bash
VITE_API_BASE_URL=https://api.example.com \
VITE_WS_BASE_URL=wss://api.example.com \
npm run build
```

See `docs/deployment.md` for the Vercel walkthrough (frontend only — the backend
needs Docker and therefore cannot run on Vercel).

## Views

| View | Data source |
|---|---|
| Workspace | `POST /api/tasks`, `GET /api/tasks/{id}`, `GET /api/tasks/{id}/events`, `WS /api/ws/tasks/{id}`, `GET/POST /api/uploads*`, `GET /api/artifacts/...` |
| Task memory | `GET /api/memory`, `POST /api/memory/{id}/invalidate` |
| Benchmarks | `GET /api/benchmark` (the report written by `evaluation/runner.py`) |
| Settings | `GET /api/settings/provider`, `PUT`/`DELETE /api/settings/provider`, `POST /api/settings/provider/test` (writes need `X-Rerun-Admin-Token` matching the backend's `RERUN_ADMIN_TOKEN`) |

## Design notes

- Design tokens (colour, spacing, type, radii, motion) live in `src/index.css`;
  secondary views are code-split, and the app uses system fonts only.
- The nine pipeline stages map onto the backend's 17-state FSM in
  `src/lib/pipeline.js`; each stage exposes a text status, so the state is never
  communicated by colour alone.
- Motion respects `prefers-reduced-motion`; every interactive element has a
  visible focus ring and the layout includes a skip link.
- Live updates use the WebSocket, reconnect with backoff, and fall back to HTTP
  polling while the socket is unavailable.
- The Settings view keeps provider keys where they belong: the key is sent once
  to the backend (memory only, never echoed back) and the `.env` export is built
  entirely in the browser, so it also works on the static Vercel deployment
  where no backend exists.

## Checks

```bash
npm run lint        # oxlint (0 errors required)
npm test            # node:test unit tests for pipeline/formatting logic
npm run check:css   # every className used in JSX exists in index.css
npm run build       # production bundle
npm run check:render# SSR render of the real app + data-driven widget assertions
npm run check       # all of the above
```

`check:render` builds `src/entry-server.jsx` and renders the application, then a
fixture pass over the timeline, validation, uploads and trace components. It
fails on render crashes, `undefined` in markup, or if backend state stops
driving the UI (for example if the active stage is not the executed one).
