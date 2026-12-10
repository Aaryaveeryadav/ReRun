"""Guards against tasks that can never finish.

A task whose worker dies or wedges used to stay in a non-terminal state forever:
the API kept reporting ``EXECUTING`` and the dashboard showed an endless spinner.
Two mechanisms close that hole — a wall-clock ceiling per task and startup recovery
of rows left behind by a restart.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.database.models import TaskModel
from app.database.repositories import TaskRepository
from app.database.session import AsyncSessionLocal, init_db
from app.schemas.enums import TaskState
from app.services import task_service
from app.services.task_service import TaskService


@pytest.mark.asyncio
async def test_worker_marks_task_failed_when_deadline_is_exceeded(monkeypatch):
    """A task that overruns MAX_TOTAL_TASK_TIME must fail, not hang."""
    await init_db()
    async with AsyncSessionLocal() as session:
        repo = TaskRepository(session)
        await repo.create_task(prompt="a task that never finishes", task_id="deadline-test")

    class HangingOrchestrator:
        def __init__(self, **kwargs):
            self.context = SimpleNamespace(current_state=TaskState.EXECUTING)

        async def run(self):
            await asyncio.sleep(30)

        async def cancel(self, reason=""):
            return True

    monkeypatch.setattr(task_service, "MasterAgentOrchestrator", HangingOrchestrator)
    monkeypatch.setattr(settings, "MAX_TOTAL_TASK_TIME", 1)

    await asyncio.wait_for(
        TaskService._run_worker(
            task_id="deadline-test",
            prompt="a task that never finishes",
            max_retries=1,
            network_policy=task_service.NetworkPolicy.DISABLED,
            initial_files=[],
        ),
        timeout=15,
    )

    async with AsyncSessionLocal() as session:
        row = await TaskRepository(session).get_task("deadline-test")
    assert row.state == TaskState.FAILED.value
    assert row.final_status == "failed"
    assert "MAX_TOTAL_TASK_TIME" in (row.error_message or "")


@pytest.mark.asyncio
async def test_worker_marks_task_failed_when_the_worker_crashes(monkeypatch):
    await init_db()
    async with AsyncSessionLocal() as session:
        repo = TaskRepository(session)
        await repo.create_task(prompt="a task that crashes", task_id="crash-test")

    class CrashingOrchestrator:
        def __init__(self, **kwargs):
            self.context = SimpleNamespace(current_state=TaskState.PLANNING)

        async def run(self):
            raise RuntimeError("boom")

        async def cancel(self, reason=""):
            return True

    monkeypatch.setattr(task_service, "MasterAgentOrchestrator", CrashingOrchestrator)

    await TaskService._run_worker(
        task_id="crash-test",
        prompt="a task that crashes",
        max_retries=1,
        network_policy=task_service.NetworkPolicy.DISABLED,
        initial_files=[],
    )

    async with AsyncSessionLocal() as session:
        row = await TaskRepository(session).get_task("crash-test")
    assert row.state == TaskState.FAILED.value
    assert "boom" in (row.error_message or "")


@pytest.mark.asyncio
async def test_startup_recovery_fails_orphans_but_spares_live_and_finished_tasks():
    await init_db()
    old = datetime.now(timezone.utc) - timedelta(seconds=600)
    async with AsyncSessionLocal() as session:
        session.add_all(
            [
                TaskModel(id="orphan", prompt="interrupted", state=TaskState.EXECUTING.value,
                          max_retries=3, network_policy="DISABLED", created_at=old),
                TaskModel(id="recent", prompt="still running", state=TaskState.EXECUTING.value,
                          max_retries=3, network_policy="DISABLED"),
                TaskModel(id="finished", prompt="done", state=TaskState.COMPLETED.value,
                          max_retries=3, network_policy="DISABLED", final_status="completed",
                          created_at=old),
            ]
        )
        await session.commit()

    recovered = await TaskService.fail_orphaned_tasks(max_age_seconds=180)
    assert recovered == 1

    async with AsyncSessionLocal() as session:
        repo = TaskRepository(session)
        orphan = await repo.get_task("orphan")
        recent = await repo.get_task("recent")
        finished = await repo.get_task("finished")

    assert orphan.state == TaskState.FAILED.value
    assert "restart" in (orphan.error_message or "")
    assert recent.state == TaskState.EXECUTING.value      # younger than the budget
    assert finished.state == TaskState.COMPLETED.value    # never rewritten
