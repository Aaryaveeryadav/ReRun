# ReRun Sandbox Image

Disposable execution image for agent-generated Python code.

## Build

```bash
docker build -t rerun-sandbox:latest ./sandbox
# or, via compose
docker compose --profile sandbox build sandbox
```

## How the host uses it

`backend/app/execution/engine.py` runs the image with:

| Flag | Why |
|---|---|
| `--network none` | no egress when the task's `NetworkPolicy` is `DISABLED` |
| `--memory`, `--memory-swap` | memory ceiling (`MAX_MEMORY_MB`) |
| `--cpus` | CPU quota (`MAX_CPU_CORES`) |
| `--pids-limit 256` | fork-bomb containment |
| `--cap-drop ALL`, `--security-opt no-new-privileges` | no capabilities escalation |
| `--read-only`, `--tmpfs /tmp` | immutable root filesystem; only `/workspace` and `/tmp` are writable |
| `--user <uid>:<gid>` | results are written as the host user |
| `-v <workspace>:/workspace -w /workspace` | the only persistent surface |

The engine refuses to execute when neither Docker nor the explicitly-enabled
local fallback is available; security policy is never relaxed to make a run work.

## Files

- `runner.py` — in-container watchdog: applies `RLIMIT_AS/CPU/FSIZE`, runs the
  program in its own process group, enforces the wall-clock timeout, and
  propagates the exit code (`124` on timeout).
- `Dockerfile` — Python 3.11 + pandas/numpy/matplotlib.
- `.dockerignore` — only `runner.py` enters the build context.

## Verify without Docker

The watchdog is a plain script, so it can be exercised directly:

```bash
cd /tmp && mkdir -p ws && printf 'print("hi")\n' > ws/main.py
(cd ws && python ../../path/to/sandbox/runner.py main.py)
```
