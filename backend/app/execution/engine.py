"""Sandboxed Execution Engine.

Executes generated (or memory-reused) programs inside an isolated workspace and
returns a raw execution result that the Runtime Observer turns into a structured
observation.

Two runners are supported, in this order:

1. ``docker``  -- primary sandbox. Network egress is disabled with
   ``--network none`` unless the configured policy allows it, memory/CPU are
   capped with kernel cgroup flags, and the container is destroyed after the run.
2. ``local_isolated_fallback`` -- deterministic POSIX fallback used only when the
   Docker daemon/image is unavailable *and* ``ALLOW_LOCAL_FALLBACK_FOR_TESTING``
   is enabled. It applies ``RLIMIT_AS`` / ``RLIMIT_CPU`` / ``RLIMIT_FSIZE`` and
   runs in a disposable directory with a scrubbed environment.

The fallback runner does NOT provide network namespace isolation; that is why it
is opt-in and refused otherwise. Security policy is never weakened here: the AST
policy engine remains the gate that decides whether code is allowed to run at
all, and this engine simply refuses to execute when no confined runner exists.
"""
from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import os
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.logging import logger
from app.schemas.enums import NetworkPolicy

# Files that are infrastructure, never deliverables.
_IGNORED_PREFIXES = (".rerun_", ".")
_IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".git", ".tmp", "node_modules"}
_IGNORED_SUFFIXES = {".pyc", ".pyo"}

# Sets kernel limits inside the child before exec'ing the real entrypoint, so we
# never rely on the notoriously fragile ``preexec_fn``.
_LIMIT_TRAMPOLINE = r"""
import os, resource, sys

mem_bytes, cpu_seconds, fsize_bytes, entrypoint = (
    int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
)

for limit, value in (
    ("RLIMIT_AS", mem_bytes),
    ("RLIMIT_CPU", cpu_seconds),
    ("RLIMIT_FSIZE", fsize_bytes),
    ("RLIMIT_CORE", 0),
):
    name = getattr(resource, limit, None)
    if name is None:
        continue
    try:
        resource.setrlimit(name, (value, value))
    except (ValueError, OSError):
        pass

os.execv(sys.executable, [sys.executable, entrypoint])
"""


_DOCKER_PROBE: Dict[str, Any] = {"checked_at": 0.0, "available": False, "error": None}
_DOCKER_PROBE_TTL_SEC = 60.0


def _probe_docker(force: bool = False) -> Tuple[bool, Optional[str]]:
    """Cached ``docker image inspect`` probe (no daemon call on every request)."""
    now = time.time()
    if not force and (now - _DOCKER_PROBE["checked_at"]) < _DOCKER_PROBE_TTL_SEC:
        return bool(_DOCKER_PROBE["available"]), _DOCKER_PROBE["error"]

    available, error = False, None
    if not shutil.which("docker"):
        error = "docker CLI not found on PATH"
    else:
        try:
            import subprocess

            probe = subprocess.run(
                ["docker", "image", "inspect", settings.DOCKER_IMAGE],
                capture_output=True,
                timeout=8,
            )
            if probe.returncode == 0:
                available = True
            else:
                error = (
                    f"image '{settings.DOCKER_IMAGE}' not available "
                    f"(docker image inspect exited {probe.returncode}); "
                    "build it with: docker build -t rerun-sandbox:latest ./sandbox"
                )
        except Exception as exc:  # pragma: no cover - environment dependent
            error = f"docker probe failed: {exc}"

    _DOCKER_PROBE.update(checked_at=now, available=available, error=error)
    return available, error


def sandbox_status(force_probe: bool = False) -> Dict[str, Any]:
    """Machine-readable description of the execution confinement in effect."""
    docker_available, docker_error = _probe_docker(force=force_probe)
    if docker_available:
        runner = "docker"
    elif settings.ALLOW_LOCAL_FALLBACK_FOR_TESTING:
        runner = "local_isolated_fallback"
    else:
        runner = "unavailable"

    return {
        "runner": runner,
        "docker_available": docker_available,
        "docker_error": docker_error,
        "image": settings.DOCKER_IMAGE,
        "network_isolation": docker_available,
        "local_fallback_enabled": bool(settings.ALLOW_LOCAL_FALLBACK_FOR_TESTING),
        "limits": {
            "max_execution_time_sec": settings.MAX_EXECUTION_TIME,
            "max_memory_mb": settings.MAX_MEMORY_MB,
            "max_cpu_cores": settings.MAX_CPU_CORES,
        },
    }


class ExecutionEngine:
    """Runs a program in the strongest confinement currently available."""

    def __init__(self, runner: Optional[str] = None):
        # ``runner`` may pin a specific backend ("docker" / "local") for tests.
        self._forced_runner = runner
        self._docker_checked = False
        self._docker_ready = False

    # ------------------------------------------------------------------ public
    async def execute_code(
        self,
        task_id: str,
        code: str,
        entrypoint: str = "main.py",
        workspace_dir: Optional[Path] = None,
        network_policy: Optional[NetworkPolicy] = None,
        timeout_seconds: Optional[int] = None,
        input_files: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Writes ``code`` into an isolated workspace and executes it.

        Returns a raw result dict consumed by
        :class:`app.observation.observer.RuntimeObserver`.
        """
        workspace = Path(workspace_dir) if workspace_dir else settings.WORKSPACE_DIR / task_id
        workspace.mkdir(parents=True, exist_ok=True)
        policy = network_policy or settings.NETWORK_POLICY
        timeout = timeout_seconds or settings.MAX_EXECUTION_TIME

        entry_path = self._write_entrypoint(workspace, entrypoint, code)
        # User-supplied inputs are read-only data, never deliverables: they are
        # locked down here and excluded from the artifact diff below.
        inputs = self._prepare_inputs(workspace, input_files)
        ignore = {entry_path} | inputs
        before = self._snapshot(workspace, ignore=ignore)

        runner = self._select_runner()
        if runner is None:
            return self._refused_result(workspace)

        started = time.time()
        if runner == "docker":
            raw = await self._run_docker(workspace, entrypoint, policy, timeout, inputs)
        else:
            raw = await self._run_local(workspace, entrypoint, timeout)

        raw["duration_ms"] = round((time.time() - started) * 1000.0, 2)
        raw["runner"] = runner
        raw["workspace"] = str(workspace)
        raw["status"] = self._status_for(raw)

        artifacts = await self._collect_artifacts(task_id, workspace, before, ignore=ignore)
        raw["artifacts"] = artifacts
        raw["inputs"] = sorted(
            str(Path(path).relative_to(workspace)) for path in inputs
        )
        return raw

    def _prepare_inputs(self, workspace: Path, input_files: Optional[List[str]]) -> set:
        """Resolves declared input files inside the workspace and makes them read-only.

        Names outside the workspace, missing files and directories are ignored
        (they cannot be trusted), so a task can never reach arbitrary host files
        through this path.
        """
        prepared: set = set()
        root = workspace.resolve()
        for raw in input_files or []:
            try:
                candidate = (root / str(raw)).resolve()
                if root not in candidate.parents or not candidate.is_file():
                    logger.warning(f"Ignoring input file outside the workspace: {raw}")
                    continue
                os.chmod(candidate, 0o444)
            except (OSError, ValueError):  # pragma: no cover - race/permissions
                continue
            prepared.add(candidate)
        return prepared

    # ------------------------------------------------------------- runner choice
    def _select_runner(self) -> Optional[str]:
        if self._forced_runner:
            return self._forced_runner

        if self._docker_ready_now():
            return "docker"

        if settings.ALLOW_LOCAL_FALLBACK_FOR_TESTING:
            logger.warning(
                "Docker sandbox unavailable; using local isolated fallback "
                "(dev/CI only, no network namespace isolation)."
            )
            return "local_isolated_fallback"

        logger.error(
            "No confined runner available: Docker is unavailable and the local "
            "fallback is disabled. Refusing to execute untrusted code."
        )
        return None

    def _docker_ready_now(self) -> bool:
        if self._docker_checked:
            return self._docker_ready

        self._docker_checked = True
        available, error = _probe_docker()
        self._docker_ready = available
        if not available and error:
            logger.warning(f"Docker sandbox unavailable: {error}")
        return available

    # ------------------------------------------------------------------ runners
    async def _run_docker(
        self,
        workspace: Path,
        entrypoint: str,
        policy: NetworkPolicy,
        timeout: int,
        read_only_inputs: Optional[set] = None,
    ) -> Dict[str, Any]:
        network_mode = "none" if policy == NetworkPolicy.DISABLED else "bridge"
        if policy != NetworkPolicy.DISABLED:
            # Be explicit: only the on/off boundary is enforced today. An
            # allowlist policy still receives a bridge network with full egress.
            logger.warning(
                f"Sandbox launched with network policy {policy.value}: egress is "
                "unfiltered (allowlist enforcement is not implemented)."
            )
        container_name = f"rerun-sbx-{uuid.uuid4().hex[:12]}"
        mount = self._host_mount_path(workspace)

        # Read-only bind mounts for uploaded inputs: the container sees the same
        # path it would on the host, but cannot modify the file.
        read_only_mounts: List[Tuple[str, str]] = []
        workspace_root = workspace.resolve()
        for input_path in sorted(read_only_inputs or set()):
            relative = Path(input_path).resolve().relative_to(workspace_root)
            read_only_mounts.append(
                (
                    str(Path(mount) / relative),
                    str(Path("/workspace") / relative),
                )
            )

        cmd = self.build_docker_command(
            workspace=mount,
            entrypoint=entrypoint,
            network_mode=network_mode,
            container_name=container_name,
            timeout=timeout,
            read_only_mounts=read_only_mounts,
        )

        # The in-container watchdog enforces the wall clock first; the host timer
        # only exists as a backstop, so give it a grace period.
        return await self._stream_process(
            cmd,
            workspace,
            timeout + 10,
            oom_marker=True,
            on_timeout=lambda: self._docker_cleanup(container_name),
        )

    @staticmethod
    def _host_mount_path(workspace: Path) -> str:
        """Path of ``workspace`` as resolved by the Docker *host*.

        When the backend runs inside a container, its own paths do not exist on
        the host, so ``docker run -v`` must be given the host-side path.
        ``SANDBOX_HOST_WORKSPACE_DIR`` provides that mapping.
        """
        workspace = Path(workspace).resolve()
        host_root = (settings.SANDBOX_HOST_WORKSPACE_DIR or "").strip()
        if not host_root:
            return str(workspace)
        try:
            relative = workspace.relative_to(Path(settings.WORKSPACE_DIR).resolve())
        except ValueError:
            # Workspace outside the managed root (tests/custom dirs): best effort.
            return str(workspace)
        return str(Path(host_root) / relative)

    @staticmethod
    def build_docker_command(
        workspace: str,
        entrypoint: str,
        network_mode: str,
        container_name: str,
        timeout: int,
        read_only_mounts: Optional[List[Tuple[str, str]]] = None,
    ) -> List[str]:
        """Builds the hardened ``docker run`` invocation (exposed for tests)."""
        cmd = [
            "docker", "run", "--rm",
            "--name", container_name,
            "--network", network_mode,
            "--memory", f"{settings.MAX_MEMORY_MB}m",
            "--memory-swap", f"{settings.MAX_MEMORY_MB}m",
            "--cpus", str(settings.MAX_CPU_CORES),
            "--pids-limit", "256",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true",
            "--read-only",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m",
            "-e", "PYTHONUNBUFFERED=1",
            "-e", "MPLBACKEND=Agg",
            "-e", "HOME=/tmp",
            "-e", "MPLCONFIGDIR=/tmp/mpl",
            "-e", f"SANDBOX_WALL_TIMEOUT={int(timeout)}",
            "-e", f"SANDBOX_MEM_MB={int(settings.MAX_MEMORY_MB)}",
            "-e", f"SANDBOX_MAX_FILE_MB={int(settings.MAX_FILE_SIZE_BYTES // (1024 * 1024))}",
            "-v", f"{workspace}:/workspace",
            "-w", "/workspace",
        ]

        # Inputs are bind-mounted read-only so generated code cannot alter them.
        for host_path, container_path in read_only_mounts or []:
            cmd += ["-v", f"{host_path}:{container_path}:ro"]

        # Write results as the invoking host user so mounted artifacts are usable.
        if hasattr(os, "getuid") and os.getuid() != 0:
            cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]

        # The image's ENTRYPOINT is the in-container watchdog; the entrypoint to
        # execute is passed as its argument.
        cmd += [settings.DOCKER_IMAGE, entrypoint]
        return cmd

    @staticmethod
    async def _docker_cleanup(container_name: str) -> None:
        """Force-removes a container whose host-side client timed out."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "rm", "-f", container_name,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=10)
            logger.warning(f"Force-removed sandbox container '{container_name}' after timeout.")
        except Exception as exc:  # pragma: no cover - environment dependent
            logger.error(f"Failed to remove sandbox container '{container_name}': {exc}")

    async def _run_local(self, workspace: Path, entrypoint: str, timeout: int) -> Dict[str, Any]:
        mem_bytes = settings.MAX_MEMORY_MB * 1024 * 1024
        fsize = settings.MAX_FILE_SIZE_BYTES
        cmd = [
            sys.executable, "-c", _LIMIT_TRAMPOLINE,
            str(mem_bytes), str(max(1, int(settings.MAX_EXECUTION_TIME))), str(fsize),
            entrypoint,
        ]
        tmp_dir = workspace / ".tmp"
        tmp_dir.mkdir(exist_ok=True)
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "MPLBACKEND": "Agg",
            "HOME": str(workspace),
            "TMPDIR": str(tmp_dir),
            "MPLCONFIGDIR": str(tmp_dir),
        }
        return await self._stream_process(cmd, workspace, timeout, env=env)

    async def _stream_process(
        self,
        cmd: List[str],
        workspace: Path,
        timeout: int,
        env: Optional[Dict[str, str]] = None,
        oom_marker: bool = False,
        on_timeout: Optional[Callable[[], Any]] = None,
    ) -> Dict[str, Any]:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(workspace),
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )

        timed_out = False
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            timed_out = True
            if on_timeout is not None:
                try:
                    await on_timeout()
                except Exception as exc:  # pragma: no cover - defensive
                    logger.warning(f"Timeout cleanup failed: {exc}")
            self._kill(proc)
            try:
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=5)
            except asyncio.TimeoutError:  # pragma: no cover - stuck kernel
                stdout_b, stderr_b = b"", b""

        stdout = self._truncate(stdout_b.decode("utf-8", errors="replace"))
        stderr = self._truncate(stderr_b.decode("utf-8", errors="replace"))
        returncode = proc.returncode if proc.returncode is not None else -9

        cpu_usage_pct, memory_mb = self._resource_usage(workspace)

        # 124 is the conventional timeout exit code; the in-container watchdog
        # uses it too, so surface it as a first-class timeout (TIMEOUT state).
        timed_out = timed_out or returncode == 124

        if timed_out:
            if "SandboxTimeout" not in stderr:
                stderr = (stderr + "\nSandboxTimeout: execution exceeded "
                          f"{timeout}s and was terminated.").strip()
            return {
                "exit_code": 124,
                "stdout": stdout,
                "stderr": stderr,
                "cpu_usage_pct": cpu_usage_pct,
                "memory_usage_mb": memory_mb,
                "oom_killed": False,
                "timeout": True,
            }

        oom_killed = returncode == -9 or (oom_marker and returncode == 137)
        if oom_killed:
            stderr = (stderr + "\nKilled: sandbox memory limit exceeded (OOM).").strip()

        exit_code = 137 if oom_killed else (returncode if returncode >= 0 else 128 - returncode)

        return {
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "cpu_usage_pct": cpu_usage_pct,
            "memory_usage_mb": memory_mb,
            "oom_killed": oom_killed,
            "timeout": False,
        }

    @staticmethod
    def _kill(proc: asyncio.subprocess.Process) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), 9)
        except (ProcessLookupError, PermissionError, AttributeError):
            try:
                proc.kill()
            except ProcessLookupError:  # pragma: no cover
                pass

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _write_entrypoint(workspace: Path, entrypoint: str, code: str) -> Path:
        name = Path(entrypoint).name or "main.py"
        path = workspace / name
        path.write_text(code, encoding="utf-8")
        return path

    @staticmethod
    def _truncate(text: str) -> str:
        limit = settings.MAX_OUTPUT_SIZE_BYTES
        if len(text.encode("utf-8", errors="replace")) <= limit:
            return text
        return text[: limit // 2] + "\n...[output truncated by sandbox]...\n"

    @staticmethod
    def _resource_usage(workspace: Path) -> Tuple[float, float]:
        """Best-effort peak RSS / CPU for the child processes (POSIX only)."""
        try:
            import resource

            usage = resource.getrusage(resource.RUSAGE_CHILDREN)
            memory_mb = round(usage.ru_maxrss / 1024.0, 2)  # Linux reports KiB
            cpu_pct = round(min(100.0, usage.ru_utime * 100.0 / max(usage.ru_utime + usage.ru_stime, 0.001)), 2)
            return cpu_pct, max(0.0, memory_mb)
        except Exception:  # pragma: no cover - platform dependent
            return 0.0, 0.0

    @staticmethod
    def _status_for(raw: Dict[str, Any]) -> str:
        if raw.get("timeout"):
            return "timeout"
        if raw.get("oom_killed"):
            return "failed"
        return "success" if raw.get("exit_code") == 0 else "failed"

    def _refused_result(self, workspace: Path) -> Dict[str, Any]:
        return {
            "status": "blocked",
            "exit_code": 1,
            "stdout": "",
            "stderr": (
                "ExecutionRefused: no confined sandbox runner is available. "
                "Build the sandbox image or enable the local fallback explicitly."
            ),
            "duration_ms": 0.0,
            "cpu_usage_pct": 0.0,
            "memory_usage_mb": 0.0,
            "oom_killed": False,
            "timeout": False,
            "artifacts": [],
            "runner": "unavailable",
            "workspace": str(workspace),
        }

    # ---------------------------------------------------------------- artifacts
    @staticmethod
    def _iter_files(workspace: Path):
        for path in sorted(workspace.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(workspace)
            if any(part in _IGNORED_DIRS for part in rel.parts):
                continue
            if any(part.startswith(_IGNORED_PREFIXES) for part in rel.parts):
                continue
            if path.suffix in _IGNORED_SUFFIXES:
                continue
            yield path, rel

    def _snapshot(self, workspace: Path, ignore: Optional[set] = None) -> Dict[str, Tuple[int, str]]:
        ignore = ignore or set()
        snapshot: Dict[str, Tuple[int, str]] = {}
        for path, rel in self._iter_files(workspace):
            if path in ignore:
                continue
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:  # pragma: no cover
                continue
            snapshot[str(rel)] = (path.stat().st_size, digest)
        return snapshot

    async def _collect_artifacts(
        self,
        task_id: str,
        workspace: Path,
        before: Dict[str, Tuple[int, str]],
        ignore: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        """Returns files created or modified by this run, archived for download."""
        ignore = ignore or set()
        archive_dir = settings.ARTIFACTS_DIR / task_id
        artifacts: List[Dict[str, Any]] = []

        for path, rel in self._iter_files(workspace):
            if path in ignore:
                continue
            try:
                data = path.read_bytes()
            except OSError:  # pragma: no cover
                continue
            if not data:
                continue

            digest = hashlib.sha256(data).hexdigest()
            previous = before.get(str(rel))
            if previous is not None and previous == (len(data), digest):
                continue  # untouched input file, not a deliverable

            archive_dir.mkdir(parents=True, exist_ok=True)
            target = archive_dir / rel.name
            try:
                target.write_bytes(data)
            except OSError:  # pragma: no cover
                target = path

            content_type = mimetypes.guess_type(rel.name)[0] or "application/octet-stream"
            artifacts.append(
                {
                    "filename": rel.name,
                    "file_type": content_type,
                    "file_size_bytes": len(data),
                    "storage_path": str(target),
                    "sha256_hash": digest,
                }
            )

        return artifacts
