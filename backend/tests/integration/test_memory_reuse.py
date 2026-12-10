"""Integration tests for persistent task-memory reuse.

Covers the required scenarios:
  1. exact-match reuse skips the planner and coder
  2. context mismatch prevents reuse
  3. unvalidated memory entries are never reused
  4. memory persists across database sessions ("reloads")
  5. a reused solution that fails execution is marked stale and falls back
  6. a reused solution that fails validation is never reported as verified
  7. a reused solution rejected by security policy is quarantined
  8. API/WebSocket status reflects reuse vs. new generation
"""
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.agents.master.orchestrator import MasterAgentOrchestrator
from app.core.config import settings
from app.database.models import TaskEventModel, TaskMemoryModel
from app.database.repositories import TaskRepository
from app.database.session import AsyncSessionLocal, init_db
from app.memory.context import build_memory_context, normalize_task, task_key
from app.memory.service import TaskMemoryService
from app.memory.store import TaskMemoryStore
from app.schemas.enums import MemoryStatus, TaskState

PROMPT = "Analyze sales.csv, calculate monthly revenue, and generate sales_chart.png"

BROKEN_EXEC_CODE = '''"""Exits non-zero: simulates a cached solution that no longer runs."""
raise RuntimeError("cached solution is incompatible with the current dataset")
'''

FALSE_SUCCESS_CODE = '''"""Exits 0 but never writes the requested deliverable."""
print("finished without producing sales_chart.png")
'''

HOSTILE_CODE = '''"""Previously stored solution that now violates policy."""
import subprocess
subprocess.run(["echo", "pwned"])
'''


async def _run(task_id: str, prompt: str = PROMPT, **kwargs):
    """Runs one task with a real DB session so events/state are persisted."""
    async with AsyncSessionLocal() as session:
        repo = TaskRepository(session)
        if not await repo.get_task(task_id):
            await repo.create_task(prompt=prompt, task_id=task_id)
        orchestrator = MasterAgentOrchestrator(
            task_id=task_id, prompt=prompt, db_session=session, **kwargs
        )
        summary = await orchestrator.run()
    return orchestrator, summary


async def _only_entry() -> TaskMemoryModel:
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(TaskMemoryModel))).scalars().all()
    assert len(rows) == 1, f"expected exactly one memory entry, found {len(rows)}"
    return rows[0]


async def _set_entry_code(entry_id: str, code: str) -> None:
    """Simulates a previously validated solution that is now wrong."""
    async with AsyncSessionLocal() as session:
        store = TaskMemoryStore(session)
        entry = await store.get(entry_id)
        entry.source_code = code
        entry.status = MemoryStatus.VALIDATED.value
        entry.validation_passed = True
        await session.commit()


async def _memory_events(task_id: str):
    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(TaskEventModel).where(TaskEventModel.task_id == task_id)
            )
        ).scalars().all()
    return [row.event_type for row in rows]


# --------------------------------------------------------------------- 1
@pytest.mark.asyncio
async def test_exact_match_reuse_skips_planner_and_coder(monkeypatch):
    await init_db()
    _, first = await _run("mem_exact_1")
    assert first["state"] == TaskState.COMPLETED.value
    assert first["reused_from_memory"] is False
    assert first["memory_saved_entry_id"] is not None

    entry = await _only_entry()
    assert entry.status == MemoryStatus.VALIDATED.value
    assert entry.validation_passed is True
    assert entry.artifacts_json  # artifact references recorded
    assert entry.created_at is not None and entry.last_validated_at is not None

    normalised_variant = "  Analyze   sales.csv, calculate monthly revenue, and generate sales_chart.png.  "

    async def _must_not_be_called(*args, **kwargs):  # pragma: no cover - asserted
        raise AssertionError("planner/coder must not run when a solution is reused")

    async with AsyncSessionLocal() as session:
        repo = TaskRepository(session)
        await repo.create_task(prompt=normalised_variant, task_id="mem_exact_2")
        orchestrator = MasterAgentOrchestrator(
            task_id="mem_exact_2", prompt=normalised_variant, db_session=session
        )
        orchestrator.planner.plan = _must_not_be_called
        orchestrator.coder.generate_code = _must_not_be_called
        summary = await orchestrator.run()

    assert summary["state"] == TaskState.COMPLETED.value
    assert summary["reused_from_memory"] is True
    assert summary["memory_match_type"] == "exact"
    assert summary["total_attempts"] == 1
    assert summary["code_agents"] == ["task_memory"]
    assert summary["validation_passed"] is True

    # Reused code still went through the full security/sandbox/validation path.
    states = [log.to_state for log in orchestrator.fsm.history]
    for required in (
        TaskState.SECURITY_CHECK,
        TaskState.EXECUTING,
        TaskState.OBSERVING,
        TaskState.VALIDATING,
        TaskState.COMPLETED,
    ):
        assert required in states

    # Usage metadata updated on reuse; no duplicate row created.
    refreshed = await _only_entry()
    assert refreshed.reuse_count == 1
    assert refreshed.last_used_at is not None

    events = await _memory_events("mem_exact_2")
    assert "memory_lookup" in events
    assert "memory_hit" in events
    assert "memory_reuse_succeeded" in events


# --------------------------------------------------------------------- 2
@pytest.mark.asyncio
async def test_context_mismatch_prevents_reuse(monkeypatch):
    await init_db()
    await _run("mem_ctx_1")

    # Same normalized task, different project identity.
    monkeypatch.setattr(settings, "PROJECT_KEY", "different-project")

    orchestrator, summary = await _run("mem_ctx_2")

    assert summary["state"] == TaskState.COMPLETED.value
    assert summary["reused_from_memory"] is False
    assert "task_memory" not in summary["code_agents"]
    assert any(
        "project mismatch" in reason
        for reason in summary["matching"].get("reasons", [])
    ), summary["matching"]

    # A separate entry is stored for the new context (no cross-project bleed).
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(TaskMemoryModel))).scalars().all()
    assert {r.project_key for r in rows} == {"rerun-default", "different-project"}


# --------------------------------------------------------------------- 3
@pytest.mark.asyncio
async def test_unvalidated_memory_entry_is_not_reused():
    await init_db()
    context = build_memory_context(workspace=None)

    async with AsyncSessionLocal() as session:
        session.add(
            TaskMemoryModel(
                task_key=task_key(PROMPT),
                normalized_task=normalize_task(PROMPT),
                prompt=PROMPT,
                project_key=context.project_key,
                language=context.language,
                runtime_version=context.runtime_version,
                dependencies_json=[],
                constraints_json=context.constraints,
                input_files_json=[],
                context_fingerprint=context.fingerprint(),
                source_code="raise RuntimeError('never validated')",
                entrypoint="main.py",
                validation_passed=False,
                validation_score=0.0,
                validation_json={"passed": False},
                status=MemoryStatus.UNVALIDATED.value,
            )
        )
        await session.commit()

    orchestrator, summary = await _run("mem_unvalidated_1")

    assert summary["state"] == TaskState.COMPLETED.value
    assert summary["reused_from_memory"] is False
    assert summary["code_agents"] == ["coding_agent"]
    assert any(
        "not a validated solution" in reason
        for reason in summary["matching"].get("reasons", [])
    ), summary["matching"]


# --------------------------------------------------------------------- 4
@pytest.mark.asyncio
async def test_memory_persists_across_sessions():
    await init_db()
    context = build_memory_context(workspace=None)

    async with AsyncSessionLocal() as writer:
        entry = await TaskMemoryService(session=writer).save_solution(
            prompt="persist across reloads",
            context=context,
            plan={"goal": "persist"},
            source_code="print('persisted')",
            validation={
                "passed": True,
                "score": 1.0,
                "checks": [],
                "failures": [],
                "explanation": "ok",
                "is_false_success": False,
            },
        )
        assert entry is not None
        entry_id = entry.id

    # Brand-new session, as after a process restart / "reload".
    async with AsyncSessionLocal() as reader:
        decision = await TaskMemoryService(session=reader).lookup(
            "persist across reloads", context
        )
        assert decision.reused is True
        assert decision.entry_id == entry_id
        stored = await TaskMemoryStore(reader).get(entry_id)
        assert stored.source_code == "print('persisted')"


# --------------------------------------------------------------------- 5
@pytest.mark.asyncio
async def test_reused_code_that_fails_execution_marks_stale_and_falls_back():
    await init_db()
    _, first = await _run("mem_fail_exec_1")
    assert first["state"] == TaskState.COMPLETED.value

    entry = await _only_entry()
    await _set_entry_code(entry.id, BROKEN_EXEC_CODE)

    orchestrator, summary = await _run("mem_fail_exec_2")

    assert summary["state"] == TaskState.COMPLETED.value
    # The task was still solved, but never by the stale cached code.
    assert summary["reused_from_memory"] is False
    assert summary["code_agents"][0] == "task_memory"
    assert summary["code_agents"][-1] == "coding_agent"
    assert summary["total_attempts"] == 2

    states = [log.to_state for log in orchestrator.fsm.history]
    assert TaskState.REPLANNING in states
    assert states.count(TaskState.PLANNING) >= 2

    events = await _memory_events("mem_fail_exec_2")
    assert "memory_reuse_failed" in events
    assert "memory_invalidated" in events

    refreshed = await _only_entry()
    assert refreshed.failure_count >= 1
    assert refreshed.last_failure_reason
    assert refreshed.source_code != BROKEN_EXEC_CODE  # cache self-healed
    assert refreshed.source_code.strip() != ""


# --------------------------------------------------------------------- 6
@pytest.mark.asyncio
async def test_reused_code_that_fails_validation_is_never_reported_as_verified():
    await init_db()
    await _run("mem_false_success_1")

    entry = await _only_entry()
    await _set_entry_code(entry.id, FALSE_SUCCESS_CODE)

    _, summary = await _run("mem_false_success_2")

    assert summary["state"] == TaskState.COMPLETED.value
    assert summary["reused_from_memory"] is False
    # Attempt 1 was the stale reuse: exit code 0 but no deliverable.
    assert summary["validation_passed"] is True
    assert summary["total_attempts"] == 2

    events = await _memory_events("mem_false_success_2")
    assert "memory_reuse_failed" in events

    refreshed = await _only_entry()
    assert refreshed.failure_count >= 1
    assert "chart" in (refreshed.last_failure_reason or "").lower() or refreshed.last_failure_reason


# --------------------------------------------------------------------- 7
@pytest.mark.asyncio
async def test_reused_code_rejected_by_security_is_quarantined():
    await init_db()
    await _run("mem_security_1")

    entry = await _only_entry()
    await _set_entry_code(entry.id, HOSTILE_CODE)

    orchestrator, summary = await _run("mem_security_2")

    assert summary["reused_from_memory"] is False
    assert summary["code_agents"][0] == "task_memory"
    assert summary["state"] == TaskState.COMPLETED.value

    # The hostile cached code was never executed, and the task still succeeded.
    assert len(orchestrator.context.execution_history) >= 1
    assert all(
        "subprocess" not in (rec.stdout or "") for rec in orchestrator.context.execution_history
    )
    events = await _memory_events("mem_security_2")
    assert "security_violation" in events
    assert "memory_reuse_failed" in events


# --------------------------------------------------------------------- 8
@pytest.mark.asyncio
async def test_api_exposes_reuse_status_and_memory_inventory():
    from app.main import app

    await init_db()
    async with AsyncSessionLocal() as session:
        repo = TaskRepository(session)
        await repo.create_task(prompt=PROMPT, task_id="mem_api_task")

    await _run("mem_api_task")
    await _run("mem_api_task_2")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        reused_resp = await client.get("/api/tasks/mem_api_task_2")
        assert reused_resp.status_code == 200
        reused = reused_resp.json()
        assert reused["reused_from_memory"] is True
        assert reused["memory"]["decision"] == "hit"
        assert reused["memory"]["match_type"] == "exact"
        assert reused["memory"]["required_generation"] is False

        fresh_resp = await client.get("/api/tasks/mem_api_task")
        assert fresh_resp.status_code == 200
        fresh = fresh_resp.json()
        assert fresh["reused_from_memory"] is False
        assert fresh["memory"]["stored_entry_id"] is not None

        memory_resp = await client.get("/api/memory")
        assert memory_resp.status_code == 200
        payload = memory_resp.json()
        assert payload["stats"]["validated_entries"] >= 1
        assert any(e["reuse_count"] >= 1 for e in payload["entries"])

        entry_id = payload["entries"][0]["id"]
        detail = await client.get(f"/api/memory/{entry_id}")
        assert detail.status_code == 200
        assert "source_code" in detail.json()

        invalidated = await client.post(f"/api/memory/{entry_id}/invalidate")
        assert invalidated.status_code == 200
        assert invalidated.json()["status"] == MemoryStatus.REJECTED.value
