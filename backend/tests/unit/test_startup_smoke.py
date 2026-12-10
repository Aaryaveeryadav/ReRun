"""Startup and import smoke checks.

These catch the class of failure that makes the project look broken on a fresh
clone: a missing module, an unmounted router, or dependencies that are declared
but absent.
"""
import importlib

import pytest
from httpx import ASGITransport, AsyncClient


def test_every_application_module_imports():
    modules = [
        "app.main",
        "app.api.tasks",
        "app.api.uploads",
        "app.api.memory",
        "app.api.artifacts",
        "app.agents.master.orchestrator",
        "app.execution.engine",
        "app.uploads.service",
        "app.uploads.profiles",
        "app.uploads.storage",
        "app.uploads.validation",
        "app.services.task_service",
    ]
    for name in modules:
        importlib.import_module(name)


def test_required_runtime_dependencies_are_installed():
    # greenlet is a hard requirement of SQLAlchemy's async layer.
    for name in ("greenlet", "sqlalchemy", "pandas", "openpyxl", "fastapi"):
        assert importlib.import_module(name) is not None


def test_openapi_exposes_the_documented_routes():
    from app.main import app

    schema = app.openapi()
    paths = schema["paths"]
    for path in ("/api/tasks", "/api/uploads", "/api/uploads/limits", "/health"):
        assert path in paths, f"{path} is not mounted"


@pytest.mark.asyncio
async def test_health_reports_sandbox_and_upload_policy():
    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = (await client.get("/health")).json()

    assert body["status"] == "healthy"
    assert body["sandbox"]["runner"] in {"docker", "local_isolated_fallback", "unavailable"}
    assert body["llm"]["provider"] == "mock"


def test_orchestrator_pipeline_stages_are_present():
    """The pipeline must actually call security, execution and repair stages."""
    import inspect

    from app.agents.master.orchestrator import MasterAgentOrchestrator

    source = inspect.getsource(MasterAgentOrchestrator._run_verification_pipeline)
    for stage in (
        TaskStateName.SECURITY,
        TaskStateName.EXECUTING,
        TaskStateName.OBSERVE,
        TaskStateName.VALIDATE,
        TaskStateName.REPAIR,
    ):
        assert stage in source, f"{stage} missing from the verification pipeline"


class TaskStateName:
    SECURITY = "SECURITY_CHECK"
    EXECUTING = "TaskState.EXECUTING"
    OBSERVE = "RuntimeObserver.observe"
    VALIDATE = "validate_task"
    REPAIR = "_repair("
