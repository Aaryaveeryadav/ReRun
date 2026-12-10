"""Tests for the Docker sandbox image contract, its watchdog, and runner selection.

These tests never require a Docker daemon: they exercise the in-container runner
directly and assert the exact hardened command the engine would issue.
"""
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.execution import engine as engine_module
from app.execution.engine import ExecutionEngine, sandbox_status

REPO_ROOT = Path(__file__).resolve().parents[3]
SANDBOX_DIR = REPO_ROOT / "sandbox"
RUNNER = SANDBOX_DIR / "runner.py"


# ------------------------------------------------------------------ image files
def test_sandbox_image_files_exist():
    assert (SANDBOX_DIR / "Dockerfile").is_file()
    assert RUNNER.is_file()
    dockerfile = (SANDBOX_DIR / "Dockerfile").read_text()
    # The engine relies on this contract: ENTRYPOINT is the watchdog, the task's
    # entrypoint arrives as an argument.
    assert "/opt/rerun/runner.py" in dockerfile
    assert "ENTRYPOINT" in dockerfile
    for package in ("pandas", "numpy", "matplotlib"):
        assert package in dockerfile


def test_sandbox_is_not_gitignored():
    """The image must be version-controlled; it used to be excluded by .gitignore."""
    gitignore = (REPO_ROOT / ".gitignore").read_text().splitlines()
    entries = [line.strip() for line in gitignore if line.strip() and not line.startswith("#")]
    assert "sandbox/" not in entries
    assert "sandbox" not in entries


# ------------------------------------------------------------------ watchdog
def _run_runner(tmp_path: Path, script: str, timeout: int = 30) -> subprocess.CompletedProcess:
    (tmp_path / "main.py").write_text(script, encoding="utf-8")
    env = {"SANDBOX_WALL_TIMEOUT": str(timeout), "SANDBOX_MEM_MB": "512"}
    import os

    env = {**os.environ, **env}
    return subprocess.run(
        [sys.executable, str(RUNNER), "main.py"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout + 30,
    )


def test_runner_propagates_exit_code(tmp_path):
    result = _run_runner(tmp_path, "import sys\nprint('out')\nsys.exit(3)\n")
    assert result.returncode == 3
    assert "out" in result.stdout
    assert "[sandbox] exit_code=3" in result.stderr


def test_runner_enforces_wall_clock_timeout(tmp_path):
    result = _run_runner(tmp_path, "import time\nwhile True:\n    time.sleep(0.2)\n", timeout=1)
    assert result.returncode == 124
    assert "SandboxTimeout" in result.stderr


def test_runner_separates_stdout_and_stderr(tmp_path):
    result = _run_runner(
        tmp_path,
        "import sys\nprint('to-stdout')\nprint('to-stderr', file=sys.stderr)\n",
    )
    assert result.returncode == 0
    assert "to-stdout" in result.stdout
    assert "to-stderr" in result.stderr
    assert "to-stderr" not in result.stdout


def test_runner_requires_an_entrypoint():
    result = subprocess.run(
        [sys.executable, str(RUNNER)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert "usage" in result.stderr


# ------------------------------------------------------------- docker command
def test_docker_command_is_hardened():
    cmd = ExecutionEngine.build_docker_command(
        workspace="/tmp/ws",
        entrypoint="main.py",
        network_mode="none",
        container_name="rerun-sbx-test",
        timeout=30,
    )

    def flag_value(flag: str) -> str:
        return cmd[cmd.index(flag) + 1]

    assert cmd[:2] == ["docker", "run"]
    assert "--rm" in cmd
    assert flag_value("--name") == "rerun-sbx-test"
    assert flag_value("--network") == "none"
    assert flag_value("--memory") == f"{settings.MAX_MEMORY_MB}m"
    assert "--memory-swap" in cmd
    assert flag_value("--cpus") == str(settings.MAX_CPU_CORES)
    assert flag_value("--pids-limit") == "256"
    assert flag_value("--cap-drop") == "ALL"
    assert "no-new-privileges:true" in flag_value("--security-opt")
    assert "--read-only" in cmd
    assert any(arg.startswith("/tmp:") for arg in cmd if arg.startswith("/tmp:"))
    assert "/tmp/ws:/workspace" in cmd
    assert flag_value("-w") == "/workspace"
    # The image's ENTRYPOINT is the watchdog, so the entrypoint is its argument.
    assert cmd[-2:] == [settings.DOCKER_IMAGE, "main.py"]
    assert "python" not in cmd
    # Policy travels to the in-container watchdog.
    for name in ("SANDBOX_WALL_TIMEOUT", "SANDBOX_MEM_MB", "SANDBOX_MAX_FILE_MB"):
        assert any(arg.startswith(f"{name}=") for arg in cmd)


def test_docker_command_opens_network_only_for_allowed_policy():
    cmd = ExecutionEngine.build_docker_command(
        workspace="/tmp/ws",
        entrypoint="main.py",
        network_mode="bridge",
        container_name="c",
        timeout=5,
    )
    assert cmd[cmd.index("--network") + 1] == "bridge"


def test_docker_command_maps_host_user_when_not_root():
    import os

    cmd = ExecutionEngine.build_docker_command(
        workspace="/tmp/ws",
        entrypoint="main.py",
        network_mode="none",
        container_name="c",
        timeout=5,
    )
    if hasattr(os, "getuid") and os.getuid() != 0:
        assert cmd[cmd.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"
    else:  # pragma: no cover - only when the suite runs as root
        assert "--user" not in cmd


# ------------------------------------------------------------ runner selection
def test_status_reports_local_fallback_when_docker_missing(monkeypatch):
    monkeypatch.setattr(engine_module, "_probe_docker", lambda force=False: (False, "no docker"))
    monkeypatch.setattr(settings, "ALLOW_LOCAL_FALLBACK_FOR_TESTING", True)

    status = sandbox_status()
    assert status["runner"] == "local_isolated_fallback"
    assert status["docker_available"] is False
    assert status["network_isolation"] is False
    assert status["docker_error"] == "no docker"


def test_status_reports_unavailable_when_fallback_disabled(monkeypatch):
    monkeypatch.setattr(engine_module, "_probe_docker", lambda force=False: (False, "no docker"))
    monkeypatch.setattr(settings, "ALLOW_LOCAL_FALLBACK_FOR_TESTING", False)

    status = sandbox_status()
    assert status["runner"] == "unavailable"
    assert ExecutionEngine()._select_runner() is None


def test_engine_refuses_to_execute_without_confinement(monkeypatch, tmp_path):
    monkeypatch.setattr(engine_module, "_probe_docker", lambda force=False: (False, "no docker"))
    monkeypatch.setattr(settings, "ALLOW_LOCAL_FALLBACK_FOR_TESTING", False)

    engine = ExecutionEngine()
    result = asyncio.run(
        engine.execute_code(task_id="refuse", code="print('hi')", workspace_dir=tmp_path)
    )
    assert result["status"] == "blocked"
    assert result["runner"] == "unavailable"
    assert "refused" in result["stderr"].lower()
    assert result["artifacts"] == []


def test_engine_prefers_docker_when_image_present(monkeypatch):
    monkeypatch.setattr(engine_module, "_probe_docker", lambda force=False: (True, None))
    engine = ExecutionEngine()
    assert engine._select_runner() == "docker"
    assert ExecutionEngine(runner="docker")._select_runner() == "docker"


# ------------------------------------------------------- timeout cleanup hook
def test_stream_process_invokes_timeout_cleanup(tmp_path):
    """A timed-out container must be force-removed, never left running."""
    engine = ExecutionEngine(runner="local_isolated_fallback")
    calls = []

    async def on_timeout():
        calls.append("cleanup")

    async def scenario():
        return await engine._stream_process(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            workspace=tmp_path,
            timeout=1,
            on_timeout=on_timeout,
        )

    result = asyncio.run(scenario())
    assert calls == ["cleanup"]
    assert result["timeout"] is True
    assert result["exit_code"] == 124


# ------------------------------------------------------------------------------
# Docker code path, exercised end-to-end through a stub `docker` binary.
# This proves command construction, workspace mounting, the in-container watchdog
# and artifact collection without requiring a Docker daemon.
# ------------------------------------------------------------------------------
STUB_DOCKER = r'''#!/usr/bin/env python3
"""Minimal docker CLI stub: emulates run / image inspect / rm."""
import os, sys

argv = sys.argv[1:]
if not argv or argv[0] == "rm":
    sys.exit(0)
if argv[0] == "image":
    sys.exit(0)
if argv[0] != "run":
    sys.exit(2)

# argv[0] is the 'run' subcommand; start parsing after it.
host, entry, i = None, None, 1
while i < len(argv):
    arg = argv[i]
    if arg == "-v":
        host = argv[i + 1].split(":")[0]
        i += 2
        continue
    if arg == "-e":
        key, _, value = argv[i + 1].partition("=")
        os.environ[key] = value
        i += 2
        continue
    if arg in ("--name", "--network", "--memory", "--memory-swap", "--cpus",
               "--pids-limit", "--cap-drop", "--security-opt", "--tmpfs", "-w", "--user"):
        i += 2
        continue
    if arg.startswith("-"):
        i += 1
        continue
    entry = argv[i + 1] if i + 1 < len(argv) else "main.py"
    break

if host is None or entry is None:
    sys.exit(2)

os.chdir(host)
python = os.environ.get("STUB_PYTHON", sys.executable)
os.execv(python, [python, os.environ["STUB_RUNNER_PATH"], entry])
'''


@pytest.fixture()
def stub_docker(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(STUB_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{settings_os_path()}")
    monkeypatch.setenv("STUB_RUNNER_PATH", str(RUNNER))
    # Run the sandboxed program with the same interpreter as the suite so the
    # stub exercises real generated code (pandas/matplotlib), as the image would.
    monkeypatch.setenv("STUB_PYTHON", sys.executable)
    return bin_dir


def settings_os_path() -> str:
    import os

    return os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")


@pytest.mark.asyncio
async def test_docker_path_runs_code_and_collects_artifacts(stub_docker, tmp_path):
    workspace = tmp_path / "ws"
    engine = ExecutionEngine(runner="docker")

    code = (
        "from pathlib import Path\n"
        "print('inside sandboxed docker path')\n"
        "Path('report.txt').write_text('artifact-content')\n"
    )

    result = await engine.execute_code(
        task_id=f"sandbox-docker-{tmp_path.name}",
        code=code,
        workspace_dir=workspace,
        timeout_seconds=15,
    )

    assert result["runner"] == "docker"
    assert result["status"] == "success"
    assert result["exit_code"] == 0
    assert "inside sandboxed docker path" in result["stdout"]

    filenames = [a["filename"] for a in result["artifacts"]]
    assert "report.txt" in filenames
    artifact = next(a for a in result["artifacts"] if a["filename"] == "report.txt")
    assert artifact["file_size_bytes"] == len("artifact-content")
    assert Path(artifact["storage_path"]).is_file()


@pytest.mark.asyncio
async def test_docker_path_enforces_in_container_timeout(stub_docker, tmp_path):
    workspace = tmp_path / "ws"
    engine = ExecutionEngine(runner="docker")

    result = await engine._run_docker(
        workspace=workspace if workspace.exists() else _ensure(workspace),
        entrypoint="main.py",
        policy=settings.NETWORK_POLICY,
        timeout=1,
    )

    assert result["exit_code"] == 124
    assert result["timeout"] is True


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "main.py").write_text(
        "import time\nwhile True:\n    time.sleep(0.2)\n", encoding="utf-8"
    )
    return path


# ------------------------------------------------------- host path mapping
def test_host_mount_path_maps_container_path_to_host(monkeypatch):
    """Backend-in-Docker: `docker run -v` needs the host path, not /app/..."""
    monkeypatch.setattr(
        settings, "SANDBOX_HOST_WORKSPACE_DIR", "/srv/rerun/backend/workspaces"
    )
    resolved = ExecutionEngine._host_mount_path(settings.WORKSPACE_DIR / "task-x")
    assert resolved == "/srv/rerun/backend/workspaces/task-x"


def test_host_mount_path_defaults_to_local_absolute(monkeypatch):
    monkeypatch.setattr(settings, "SANDBOX_HOST_WORKSPACE_DIR", None)
    workspace = settings.WORKSPACE_DIR / "task-y"
    assert ExecutionEngine._host_mount_path(workspace) == str(workspace.resolve())


def test_host_mount_path_handles_unmanaged_directories(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "SANDBOX_HOST_WORKSPACE_DIR", "/srv/workspaces")
    assert ExecutionEngine._host_mount_path(tmp_path) == str(tmp_path.resolve())


def test_compose_declares_sandbox_image_and_host_mapping():
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    assert "rerun-sandbox:latest" in compose
    assert "SANDBOX_HOST_WORKSPACE_DIR" in compose
    # The obsolete compose file version key triggers warnings on Compose v2.
    assert not compose.lstrip().startswith("version:")
