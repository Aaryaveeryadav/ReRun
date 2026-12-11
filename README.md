# ReRun

### Technical Title
**ReRun: A Hierarchical Autonomous Coding Agent with Runtime-Guided Recovery, Sandboxed Execution, and Task-Level Verification**

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-19-61DAFB.svg)](https://react.dev)
[![Docker](https://img.shields.io/badge/Docker-Sandboxed-2496ED.svg)](https://www.docker.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## 1. Project Overview & Research Positioning

ReRun is a modular autonomous execution and recovery platform that transforms natural language tasks into verified, sandboxed execution outcomes. 

Rather than functioning as a passive chatbot or naive code generator, ReRun implements a closed-loop autonomous lifecycle:

$$\text{UNDERSTAND} \rightarrow \text{PLAN} \rightarrow \text{DELEGATE} \rightarrow \text{GENERATE} \rightarrow \text{SECURE} \rightarrow \text{EXECUTE} \rightarrow \text{OBSERVE} \rightarrow \text{DIAGNOSE} \rightarrow \text{REPAIR} \rightarrow \text{VALIDATE}$$

### What ReRun Claims:
- **Hierarchical Supervision**: A central Master Agent supervises execution states, lifecycle transitions, and stopping limits.
- **Runtime-Guided Targeted Recovery**: An empirical 17-class error taxonomy providing differentiated repairs instead of blind regeneration.
- **Execution-History-Aware Memory**: Tracks code versions, parent diffs, and repeated error signatures to prevent circular repairs.
- **Task-Level Semantic Verification**: Rigorously separates **Execution Success (Exit Code 0)** from **Task Completion** ($\text{Exit Code } 0 \neq \text{Task Success}$), detecting and resolving False Successes.
- **Defense-in-Depth Sandboxing**: Multi-layered execution security combining static AST inspection, disposable Docker containers, kernel cgroups, and network isolation (`--network none`).
- **Persistent Task Memory**: A previously validated solution is reused — skipping planning and generation — when the same task recurs in a compatible project/environment context. Reused code is still re-checked by security, re-executed in the sandbox, and re-validated before it can be reported as success; entries that fail are marked stale.

### What ReRun Does NOT Claim:
- It is *not* "the first autonomous coding agent" (autonomous coding, self-debugging, and sandboxing already exist in research and industry).
- It does *not* claim "Docker makes execution completely secure" (container isolation is a mitigation layer, not a silver bullet).

---

## 2. Architecture & State Machine

```mermaid
graph TD
    User([User / Web Dashboard]) <-->|REST & WebSockets| API[FastAPI Gateway]
    API <-->|State Bus| Master[Master Agent Orchestrator]
    
    subgraph Master Supervision
        Master --> Context[Task Context & Execution Memory]
        Master --> FSM[17-State Finite State Machine]
    end

    subgraph Specialized Agent Hierarchy
        Master -->|1. Decompose Task| Planner[Planner Agent]
        Planner -->|Plan JSON| Master
        Master -->|2. Generate Code| Coder[Coding Agent]
        Coder -->|Python Source| Master
        Master -->|3. Diagnose & Patch| Recovery[Debug & Recovery Agent]
        Recovery -->|Targeted Repair| Master
        Master -->|4. Verify Outcomes| Validator[Task Validation Agent]
        Validator -->|Pass / False Success| Master
    end

    subgraph Defense-in-Depth Sandboxed Execution
        Master -->|Pre-Execution Check| SecEngine[Static AST Policy Engine]
        SecEngine -->|Allowed| Container[Primary Docker Sandbox]
        Container --> Cgroups[Kernel Cgroups CPU/Memory Caps]
        Container --> NetIso[Network Isolation --network none]
    end

    subgraph Runtime Observation
        Container -->|Raw Output Streams| Observer[Runtime Observer]
        Observer --> Classifier[17-Class Error Classifier]
        Observer --> Artifacts[Artifact Collector & Archiver]
        Observer -->|Structured Report| Master
    end
```

### The 17-State Finite State Machine:
`RECEIVED` $\rightarrow$ `PLANNING` $\rightarrow$ `PLAN_READY` $\rightarrow$ `GENERATING` $\rightarrow$ `SECURITY_CHECK` $\rightarrow$ `EXECUTING` $\rightarrow$ `OBSERVING` $\rightarrow$ `ANALYZING_FAILURE` $\rightarrow$ `REPAIRING` $\rightarrow$ `RETRYING` $\rightarrow$ `VALIDATING` $\rightarrow$ `REPLANNING` $\rightarrow$ `COMPLETED` / `FAILED` / `BLOCKED` / `TIMEOUT` / `CANCELLED`.

---

## 3. Experimental Evaluation Results

ReRun was evaluated against standard baselines across our benchmark suite (`evaluation/benchmark_report.json`):

| System Configuration | Final Success Rate | First Attempt Success | Avg Attempts | False Success Rate |
|---|---|---|---|---|
| **Baseline A (One-Shot LLM)** | 85.7% | 85.7% | 1.00 | **14.3%** |
| **Baseline B (Simple Retry)** | 85.7% | 85.7% | 1.29 | **14.3%** |
| **ReRun (Proposed System)** | **100.0%** | 85.7% | 1.29 | **0.0%** |

- **False Success Elimination**: Baseline A and B both suffered a 14.3% false-success rate when code exited 0 without saving required deliverables. ReRun caught and repaired 100% of these cases.
- **Autonomous Recovery**: ReRun successfully recovered from injected runtime exceptions (e.g. `KeyError` in pandas columns) on Attempt 2.

---

## 4. Quickstart & Local Execution

### 1. Prerequisites
- Python 3.10+ (3.11/3.12 recommended). On Windows install from python.org and
  tick **“Add python.exe to PATH”**.
- Node.js **20.19+ or 22.12+** — Vite 8 refuses older runtimes. The LTS installer
  from nodejs.org is fine.
- Docker (recommended, for the isolated sandbox; without it ReRun falls back to a
  weaker local runner — `ALLOW_LOCAL_FALLBACK_FOR_TESTING`, dev only)

### 2. Backend Setup

If PowerShell answers `No suitable Python runtime found` or `python` is not
recognised, no interpreter is installed (or only the Microsoft Store alias).
Install one, reopen the terminal, and confirm `py -0` lists it:

```powershell
winget install -e --id Python.Python.3.12    # or the python.org installer,
                                             # ticking "Add python.exe to PATH"
py -0                                        # lists installed runtimes
```

```powershell
# Create & activate virtual environment (Windows; use 'python' if you have no launcher)
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1      # PowerShell
# .\.venv\Scripts\activate.bat      # cmd.exe

# PowerShell blocks the script on a fresh profile; allow it for this session only:
# Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

# Install backend dependencies ('python -m pip' works even when pip.exe is blocked)
python -m pip install -r backend/requirements.txt

# Optional but recommended: build the sandbox image (see section 5)
docker build -t rerun-sandbox:latest ./sandbox

# Run the backend from the repository root
python run.py            # http://localhost:8000  ·  API docs at /docs
```

`python run.py` is the supported entrypoint: it puts `backend/` on `sys.path` and
runs from the repository root, so `rerun.db`, `workspaces/` and `artifacts_store/`
land in the repo. The equivalent is
`uvicorn app.main:app --app-dir backend --port 8000 --reload`.

> `uvicorn backend.app.main:app` (previously documented) fails with
> `ModuleNotFoundError: No module named 'app'` — the application imports itself as
> `app.*`, so `backend/` must be the import root.

### 3. Frontend Setup

The dashboard has four views: **Workspace** (compose, live pipeline, trace,
generated code, artifacts), **Task memory** (validated solutions that can be
reused), **Benchmarks** (measured results from `evaluation/runner.py`) and
**Settings** (model provider + `.env` export). Every
value on screen comes from the API; when the backend is unreachable or a feature
is unavailable the UI says so instead of showing a placeholder result.

```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173` to access the live dashboard. The Vite dev server
forwards `/api/*` and `/health` to the backend on port 8000 (override with
`VITE_API_TARGET`), so start the backend first; in production FastAPI serves the
built SPA itself.

Windows notes:

- If `python` opens the Microsoft Store, use the launcher instead: `py -3.12 -m venv .venv`.
- Allow the first run through Windows Defender Firewall on private networks, or
  the dashboard cannot reach the API.
- Ports 8000 and 5173 must be free (`netstat -ano | findstr :8000`).
- `No suitable Python runtime found` (and then `Activate.ps1` not recognised):
  the venv was never created because no interpreter exists — see section 2.
- `Program 'pip.exe' failed to run: An Application Control policy has blocked this
  file`: a WDAC/AppLocker/Smart App Control rule forbids the `pip.exe` launcher.
  Run pip as a module instead — `python -m pip install -r backend/requirements.txt`
  — which only executes `python.exe`. The same applies to other console scripts
  (`python -m pytest`, `python -m uvicorn …`). `python run.py` is unaffected: it
  imports uvicorn in-process and never spawns those exes.
- The database, uploads, workspaces and artifacts all live in the repository root
  (`rerun.db`, `uploads/`, `workspaces/`, `artifacts_store/`); deleting those is a
  clean reset.
- There is no `.env` in the repository. Create it with
  `Copy-Item .env.example .env` in PowerShell, or use **Settings → Model provider →
  Download .env** in the dashboard, which writes a correct file for you.

### 3.1 Connecting a model provider (API key)

The default `LLM_PROVIDER=mock` is deterministic and needs **no API key**, so a
fresh checkout runs end-to-end offline — but the code it produces comes from
built-in templates, not from a model. The dashboard says so explicitly: while
the mock is active a warning banner sits above the composer and the header shows
a `mock model` chip. To generate real code and real self-repair:

1. Create the environment file **at the repository root** (next to `backend/`):

   ```bash
   cp .env.example .env
   ```

2. Fill in one provider block and save:

   ```ini
   # --- hosted: OpenAI ---
   LLM_PROVIDER=openai
   LLM_MODEL=gpt-4.1-mini
   OPENAI_API_KEY=sk-...            # keep this only in .env, never in git

   # --- hosted: Google Gemini ---
   # LLM_PROVIDER=gemini
   # LLM_MODEL=gemini-2.5-flash
   # GEMINI_API_KEY=...

   # --- local: Ollama, no key required ---
   # LLM_PROVIDER=ollama
   # LLM_MODEL=qwen2.5-coder:7b
   # OLLAMA_BASE_URL=http://localhost:11434
   ```

   `LLM_API_KEY` also works as a generic fallback for either hosted provider.

3. Restart the backend (`python run.py`) so the new environment is loaded.

4. Verify:

   ```bash
   curl -s localhost:8000/health | jq '.llm'
   # { "provider": "openai", "ready": true, "reason": null }
   ```

   `ready: false` always names the missing variable. The dashboard header chip
   turns into `<provider> model` and the mock warning disappears.

#### Option B — from the dashboard (no file hunting)

The repo does not ship a `.env` (it holds secrets) and dotfiles are hidden in
most file managers, so the **Settings → Model provider** view covers both paths
without touching the filesystem directly:

- **Apply to this backend** — pick a provider, paste the key, enter the
  backend's `RERUN_ADMIN_TOKEN`, and press *Apply*. The key is validated with one
  real model call ("Test credentials") and then held in backend memory: new
  tasks use it immediately, it is never written to SQLite or the logs, and it
  disappears when the backend restarts.
- **Download .env** — builds the exact `.env` file in the browser (nothing is
  uploaded), so you can drop it next to `run.py` for a permanent setup.

Enable the write half on the backend first:

```ini
RERUN_ADMIN_TOKEN=<a long random string>
```

Without that variable the panel still shows provider status and the `.env`
export, but every write endpoint answers `403` — the safe default, so nobody who
can load the page can redirect the model.

Notes:

- Keys are read **only** by the backend. Nothing is sent to the browser; the UI
  receives the provider name and readiness flag from `/health`, and a runtime
  key can never be read back out of `GET /api/settings/provider`.
- `.env` is git-ignored. In Docker Compose, pass the same values through
  `env_file: .env` (already configured).
- Every model call is bounded by `MAX_LLM_CALLS_PER_TASK` (default 15) and
  `LLM_TIMEOUT` (60 s), so a slow provider cannot stall the pipeline.
- `LLM_PROVIDER=ollama` uses a local server; install it with
  `ollama serve` and `ollama pull qwen2.5-coder:7b` first.

### 3.2 Data Uploads

Attach a CSV, JSON, TXT, Markdown or XLSX file to a task. Uploads are validated
(type allowlist, size limit, sanitised names), stored under `uploads/<id>/`, and
copied into the task workspace as read-only `inputs/<name>` files.

```bash
# 1. Upload
curl -F "file=@sales.csv" http://localhost:8000/api/uploads
# -> {"upload_id":"…","filename":"sales.csv","size_bytes":149,
#     "profile":{"kind":"table","columns":[{"name":"date","dtype":"object"}, …],
#                "row_count":6,"preview":[…]}}

# 2. Reference it when submitting the task
curl -X POST http://localhost:8000/api/tasks -H 'Content-Type: application/json' \
  -d '{"prompt":"Analyze sales.csv and generate sales_chart.png",
       "upload_ids":["<upload_id>"]}'
```

The model sees only a bounded profile (column names, types, a five-row preview,
or a short text excerpt) — never the dataset itself. Generated code reads
`inputs/<name>` inside the sandbox, where the file is mounted read-only. Limits
are configurable via `MAX_UPLOAD_SIZE_BYTES` (default 10 MB) and
`ALLOWED_UPLOAD_EXTENSIONS`; `GET /api/uploads/limits` advertises them to the UI.
XLSX support requires `openpyxl`, which ships in `backend/requirements.txt` and in
the sandbox image.

### 3.3 Persistent Task Memory

Validated solutions are stored in the `task_memory` table and reused for identical
tasks when the project context is compatible. Reused code is always re-verified
through security, sandbox execution and task validation before it is reported as
success.

```bash
# Inspect the reuse cache
curl http://localhost:8000/api/memory

# Reject an entry so it is never reused
curl -X POST http://localhost:8000/api/memory/<entry_id>/invalidate
```

Configure with `PROJECT_KEY`, `MEMORY_ENABLED`, `MEMORY_MAX_CANDIDATES`, and
`MEMORY_MIN_SIMILARITY`. Full design: [docs/task-memory.md](docs/task-memory.md).

### 4. Running the Test Suite
```powershell
.\.venv\Scripts\pytest backend/tests -v
```

### 5. Running the Benchmark Suite
```powershell
.\.venv\Scripts\python evaluation/runner.py
```

---

## 5. Docker Compose Deployment

The backend executes agent-generated code in a dedicated sandbox image. Build it
first — without it ReRun will refuse to execute (or fall back to the local
runner if `ALLOW_LOCAL_FALLBACK_FOR_TESTING=true`).

```bash
# Build the sandbox image (Dockerfile + in-container watchdog live in ./sandbox)
docker build -t rerun-sandbox:latest ./sandbox
# equivalent via compose:
# docker compose --profile sandbox build sandbox

# Launch full stack (PostgreSQL + Backend + React Frontend)
docker compose up --build -d
```

- Frontend: `http://localhost:3000`
- Backend API Docs: `http://localhost:8000/docs`
- Conformance check: `curl http://localhost:8000/health` reports the active runner

```json
{
  "status": "healthy",
  "docker_available": true,
  "sandbox": {
    "runner": "docker",
    "docker_available": true,
    "image": "rerun-sandbox:latest",
    "network_isolation": true,
    "local_fallback_enabled": false,
    "limits": {"max_execution_time_sec": 30, "max_memory_mb": 512, "max_cpu_cores": 1.0}
  }
}
```

Each task runs with `--network none` (unless the task's `NetworkPolicy` allows
egress), `--memory`/`--cpus`/`--pids-limit` caps, `--cap-drop ALL`,
`--security-opt no-new-privileges`, `--read-only` root filesystem, a writable
`/workspace` mount, and the host UID mapped in so artifacts are owned by you.
See [sandbox/README.md](sandbox/README.md) for the full contract.

---

## 6. Directory Structure

```text
rerun/
├── backend/
│   ├── app/
│   │   ├── api/                     # REST & WebSocket endpoints
│   │   ├── agents/
│   │   │   ├── master/              # Master Agent Orchestrator & TaskContext
│   │   │   ├── planner/             # Planner Agent (Task decomposition)
│   │   │   ├── coding/              # Coding Agent (Python generator)
│   │   │   ├── recovery/            # History-aware Debug & Recovery Agent
│   │   │   └── validator/           # Task Validation & False-Success Detector
│   │   ├── security/                # AST static policy & path traversal guard
│   │   ├── execution/               # Sandboxed Execution Engine (Docker + isolated fallback)
│   │   ├── observation/             # Runtime Observer & 15-class Error Classifier
│   │   ├── memory/                  # Persistent task memory (context, store, reuse service)
│   │   ├── llm/                     # Multi-provider LLM abstraction (Mock/OpenAI)
│   │   ├── database/                # SQLAlchemy async models & session
│   │   └── main.py                  # FastAPI entrypoint
│   └── tests/                       # Complete automated unit & integration tests
├── frontend/                        # React + Vite dashboard
├── sandbox/                         # Dockerfile & in-container watchdog runner
├── evaluation/                      # Standard benchmark tasks & baseline comparison
├── docs/                            # Comprehensive technical & research documentation
├── docker-compose.yml
└── README.md
```

---

## 7. License

Distributed under the MIT License.
