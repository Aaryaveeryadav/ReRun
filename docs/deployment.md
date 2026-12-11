# Deployment Guide

## 1. Local Development Mode (Zero Docker Dependency)

ReRun is designed to be runnable immediately on developer workstations:

### Prerequisites:
- Python 3.10+
- Node.js 20.19+ or 22.12+ (Vite 8 requirement)

### Setup:
```bash
# 1. Activate virtual environment
.venv\Scripts\activate  # Windows
# source .venv/bin/activate  # Linux/macOS

# 2. Run Backend (from the repository root; puts backend/ on sys.path)
python run.py
# equivalent: uvicorn app.main:app --app-dir backend --port 8000 --reload

# 3. In another terminal, run Frontend
cd frontend
npm run dev
```
Open `http://localhost:5173` in your browser.

---

## 2. Sandbox Image (required for isolated execution)

ReRun runs agent-generated code inside the `rerun-sandbox` image. The image is
small and auditable (`sandbox/Dockerfile`, `sandbox/runner.py`):

```bash
docker build -t rerun-sandbox:latest ./sandbox
# or: docker compose --profile sandbox build sandbox
```

### Runner selection

| Condition | Runner | Network isolation |
|---|---|---|
| `docker image inspect rerun-sandbox:latest` succeeds | `docker` | yes (`--network none` unless policy allows egress) |
| Docker missing/unavailable **and** the local fallback is enabled (default outside `ENVIRONMENT=production`, never in it) | `local_isolated_fallback` | no (RLIMITs + disposable directory only) — dev/CI |
| neither | refuses to execute (`ExecutionRefused`) | — |

`GET /health` reports which runner is active, plus the reason Docker is
unavailable, so a misconfigured host fails loudly instead of silently degrading:

```bash
curl -s http://localhost:8000/health | jq .sandbox
```

### What the container may do

- write only to `/workspace` (the mounted task workspace) and `/tmp` (tmpfs)
- no network interfaces when the policy is `DISABLED`
- no capabilities, no privilege escalation, PID limit 256
- memory/CPU ceilings from `MAX_MEMORY_MB` / `MAX_CPU_CORES`
- wall-clock ceiling enforced inside the container by the watchdog (`124` on
  timeout), with a host-side backstop that force-removes the container

Artifacts produced in `/workspace` are archived to `artifacts_store/<task_id>/`
and served by `GET /api/artifacts/{task_id}/{filename}`.

### Backend running inside a container

`docker run -v` resolves paths on the **Docker host**, not inside the backend
container. When ReRun itself is containerised (as in `docker-compose.yml`), set:

```yaml
environment:
  - WORKSPACE_DIR=/app/workspaces              # path inside the backend container
  - SANDBOX_HOST_WORKSPACE_DIR=${PWD}/backend/workspaces  # same directory on the host
```

The engine then mounts `<SANDBOX_HOST_WORKSPACE_DIR>/<task_id>` instead of the
container-internal path. Without it the sandbox would mount an empty directory
and no artifacts would be returned (`docker-compose.yml` already wires this).

### Verifying without a daemon

`sandbox/runner.py` is a plain Python script and is exercised directly by the
test suite (`backend/tests/unit/test_sandbox_isolation.py`), together with the
exact `docker run` command the engine emits.

## 3. Production Deployment via Docker Compose

```bash
# Sandbox image first (the backend mounts docker.sock and runs it per task)
docker build -t rerun-sandbox:latest ./sandbox

# Launch full stack (Postgres + Backend + Frontend)
docker compose up --build -d
```

The local fallback is **off by default when `ENVIRONMENT=production`**, so a
missing sandbox image stops execution with `ExecutionRefused` instead of
degrading to the unconfined runner. Setting
`ALLOW_LOCAL_FALLBACK_FOR_TESTING=true` re-enables it explicitly (dev/CI only).

Frontend available at `http://localhost:3000`.
FastAPI documentation available at `http://localhost:8000/docs`.
PostgreSQL available at `localhost:5432`.

## Hosting the dashboard on Vercel

The **frontend** is a static Vite build and deploys to Vercel cleanly. The
**backend cannot run on Vercel**: it needs a Docker daemon for the sandbox, a
writable filesystem for uploads/artifacts and SQLite, and tasks that outlive a
single request. Host the API on a container host (Docker Compose, Fly.io, a VM)
and point the UI at it.

1. Import the repository in Vercel.
2. Set **Root Directory** to `frontend` (framework preset: Vite, build
   `npm run build`, output `dist` — also recorded in `frontend/vercel.json`).
3. Add environment variables for the project:

   | Variable | Example | Purpose |
   |---|---|---|
   | `VITE_API_BASE_URL` | `https://api.example.com` | REST base (defaults to same origin) |
   | `VITE_WS_BASE_URL` | `wss://api.example.com` | live task stream (defaults to the API origin) |

4. On the backend, add the Vercel domain to `CORS_ORIGINS` so browser requests
   are accepted.

Without `VITE_API_BASE_URL` the deployed UI shows an explicit
"cannot reach the backend" banner instead of pretending to work — the interface
never fabricates a successful run.

### Where the model API key goes on a Vercel deployment

A static site cannot hold a provider key: anything baked into the bundle is
public the moment it ships. So the deployed dashboard never stores one — it
exposes two honest options in **Settings → Model provider**:

1. **Download .env** (works with no backend attached). The file is generated in
   your browser from the fields you type and is never uploaded. Move it next to
   `run.py` on the machine that runs the backend, restart, done. This is the fix
   for "I can't find the .env file": the repo doesn't ship one and dotfiles are
   hidden by default.
2. **Apply to this backend** (works once the UI points at a real backend). Set
   `RERUN_ADMIN_TOKEN` on the backend, paste the same value into the panel, and
   the key is held in backend memory for the life of the process. Requires
   `VITE_API_BASE_URL` plus the Vercel origin in `CORS_ORIGINS`; the panel is
   read-only (`403` on writes) when the token is unset.

### Environment matrix

| Concern | Docker Compose (self-hosted) | Vercel |
|---|---|---|
| Dashboard (static UI) | yes | yes |
| FastAPI backend | yes | no |
| Sandboxed execution | yes (Docker) | n/a |
| Uploads / artifacts / SQLite | volume | n/a |
| Provider key storage | `.env` or runtime (memory) | never — export `.env` instead |

