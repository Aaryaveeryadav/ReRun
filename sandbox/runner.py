#!/usr/bin/env python3
"""In-container watchdog for ReRun sandboxed execution.

Entrypoint of the ``rerun-sandbox`` image. It is deliberately tiny so the image
stays auditable:

1. applies kernel limits to the child (defence in depth on top of the container's
   cgroup caps),
2. executes the program as its own process group,
3. enforces the wall-clock ceiling inside the container, so a hung program cannot
   outlive its container even if the host-side client is killed,
4. propagates the child's exit code (124 on timeout).

All configuration arrives through environment variables so the host engine stays
the single source of truth for policy.
"""
import os
import resource
import signal
import subprocess
import sys
import time


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: runner.py <entrypoint>\n")
        return 2

    entrypoint = argv[1]
    timeout = max(1, _env_int("SANDBOX_WALL_TIMEOUT", 30))
    memory_mb = max(64, _env_int("SANDBOX_MEM_MB", 512))
    max_file_mb = max(1, _env_int("SANDBOX_MAX_FILE_MB", 50))

    def _limits() -> None:
        memory_bytes = memory_mb * 1024 * 1024
        file_bytes = max_file_mb * 1024 * 1024
        for limit, value in (
            ("RLIMIT_AS", memory_bytes),
            ("RLIMIT_CPU", timeout),
            ("RLIMIT_FSIZE", file_bytes),
            ("RLIMIT_CORE", 0),
        ):
            name = getattr(resource, limit, None)
            if name is None:
                continue
            try:
                resource.setrlimit(name, (value, value))
            except (ValueError, OSError):
                pass
        # Own process group so the timeout path can kill the whole tree.
        os.setsid()

    started = time.time()
    try:
        proc = subprocess.Popen(
            [sys.executable, entrypoint],
            stdout=sys.stdout,
            stderr=sys.stderr,
            stdin=subprocess.DEVNULL,
            preexec_fn=_limits,
            close_fds=True,
        )
    except OSError as exc:
        sys.stderr.write(f"SandboxLaunchError: {exc}\n")
        return 127

    try:
        exit_code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover - kernel stuck
            pass
        sys.stderr.write(
            f"\nSandboxTimeout: execution exceeded {timeout}s and was terminated "
            "by the in-container watchdog.\n"
        )
        return 124

    elapsed_ms = int((time.time() - started) * 1000)
    sys.stderr.write(f"[sandbox] exit_code={exit_code} wall_ms={elapsed_ms}\n")
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
