"""A missing sandbox must refuse execution, never quietly use the host."""
import pytest

from app.core.config import settings
from app.execution.engine import ExecutionEngine

CODE = "print('hello from generated code')\n"


def test_fallback_is_opt_in_outside_development(monkeypatch):
    from app.core.config import Settings

    production = Settings(ENVIRONMENT="production", ALLOW_LOCAL_FALLBACK_FOR_TESTING=None)
    assert production.ALLOW_LOCAL_FALLBACK_FOR_TESTING is False

    development = Settings(ENVIRONMENT="development", ALLOW_LOCAL_FALLBACK_FOR_TESTING=None)
    assert development.ALLOW_LOCAL_FALLBACK_FOR_TESTING is True

    opted_in = Settings(ENVIRONMENT="production", ALLOW_LOCAL_FALLBACK_FOR_TESTING=True)
    assert opted_in.ALLOW_LOCAL_FALLBACK_FOR_TESTING is True


@pytest.mark.asyncio
async def test_no_runner_means_no_execution(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LOCAL_FALLBACK_FOR_TESTING", False)
    monkeypatch.setattr(settings, "ARTIFACTS_DIR", tmp_path / "artifacts")
    workspace = tmp_path / "ws"
    workspace.mkdir()

    engine = ExecutionEngine()
    monkeypatch.setattr(engine, "_docker_ready_now", lambda: False)

    result = await engine.execute_code(
        task_id="refusal", code=CODE, workspace_dir=workspace
    )

    assert result["status"] == "blocked"
    assert result["runner"] == "unavailable"
    assert "ExecutionRefused" in result["stderr"]
    # Nothing was executed: no output, no artifacts, no side effects.
    assert result["stdout"] == ""
    assert result["artifacts"] == []
    assert not list(workspace.glob("*.txt"))


@pytest.mark.asyncio
async def test_refusal_is_reported_as_a_failed_task(tmp_path, monkeypatch):
    from app.agents.master.orchestrator import MasterAgentOrchestrator

    monkeypatch.setattr(settings, "ALLOW_LOCAL_FALLBACK_FOR_TESTING", False)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", tmp_path / "ws")
    monkeypatch.setattr(settings, "ARTIFACTS_DIR", tmp_path / "artifacts")

    orchestrator = MasterAgentOrchestrator(
        task_id="no-sandbox", prompt="print hello and write out.txt"
    )
    monkeypatch.setattr(orchestrator.executor, "_docker_ready_now", lambda: False)

    summary = await orchestrator.run()

    assert summary["state"] in ("FAILED", "BLOCKED")
    assert summary["validation_passed"] is False
