"""Inputs handed to the sandbox: read-only, inside the workspace, not artifacts."""
import os

import pytest

from app.core.config import settings
from app.execution.engine import ExecutionEngine

SIMPLE_SCRIPT = """
import json, os
print("cwd:", os.getcwd())
with open("inputs/sales.csv") as handle:
    rows = handle.read().strip().splitlines()
print("rows:", len(rows))
with open("report.json", "w") as handle:
    json.dump({"rows": len(rows)}, handle)
"""


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "ws"
    (ws / "inputs").mkdir(parents=True)
    (ws / "inputs" / "sales.csv").write_text("a,b\n1,2\n3,4\n")
    return ws


def test_prepare_inputs_locks_files_down(workspace):
    engine = ExecutionEngine()
    prepared = engine._prepare_inputs(workspace, ["inputs/sales.csv"])

    target = (workspace / "inputs" / "sales.csv").resolve()
    assert prepared == {target}
    assert target.stat().st_mode & 0o777 == 0o444


def test_prepare_inputs_ignores_escapes_and_missing_files(workspace, tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("nope")

    engine = ExecutionEngine()
    prepared = engine._prepare_inputs(
        workspace, ["../secret.txt", str(outside), "inputs/missing.csv", "inputs"]
    )
    assert prepared == set()


def test_docker_command_mounts_inputs_read_only():
    cmd = ExecutionEngine.build_docker_command(
        workspace="/srv/ws",
        entrypoint="main.py",
        network_mode="none",
        container_name="rerun-sbx-test",
        timeout=30,
        read_only_mounts=[("/srv/ws/inputs/sales.csv", "/workspace/inputs/sales.csv")],
    )
    assert "/srv/ws/inputs/sales.csv:/workspace/inputs/sales.csv:ro" in cmd


@pytest.mark.asyncio
async def test_inputs_are_excluded_from_artifacts(workspace, monkeypatch):
    monkeypatch.setattr(settings, "ARTIFACTS_DIR", workspace.parent / "artifacts")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_FALLBACK_FOR_TESTING", True)

    engine = ExecutionEngine()
    engine._forced_runner = "local_isolated_fallback"
    result = await engine.execute_code(
        task_id="inputs-artifacts",
        code=SIMPLE_SCRIPT,
        workspace_dir=workspace,
        input_files=["inputs/sales.csv"],
    )

    assert result["status"] == "success", result.get("stderr")
    assert result["inputs"] == ["inputs/sales.csv"]
    names = {artifact["filename"] for artifact in result["artifacts"]}
    assert "report.json" in names          # produced by the program
    assert "sales.csv" not in names        # supplied by the user


@pytest.mark.asyncio
@pytest.mark.skipif(os.getuid() == 0, reason="root bypasses file permissions")
async def test_generated_code_cannot_overwrite_an_input(workspace, monkeypatch):
    monkeypatch.setattr(settings, "ARTIFACTS_DIR", workspace.parent / "artifacts")

    engine = ExecutionEngine()
    engine._forced_runner = "local_isolated_fallback"
    result = await engine.execute_code(
        task_id="inputs-readonly",
        code=(
            "try:\n"
            "    with open('inputs/sales.csv', 'w') as handle:\n"
            "        handle.write('tampered')\n"
            "    print('WRITE ALLOWED')\n"
            "except PermissionError:\n"
            "    print('DENIED')\n"
        ),
        workspace_dir=workspace,
        input_files=["inputs/sales.csv"],
    )

    assert "DENIED" in result["stdout"]
    assert (workspace / "inputs" / "sales.csv").read_text() == "a,b\n1,2\n3,4\n"
