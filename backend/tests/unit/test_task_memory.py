"""Unit tests for persistent task memory: keys, context gates, dedupe, tokens."""
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.database.models import TaskMemoryModel
from app.database.session import AsyncSessionLocal, init_db
from app.memory.context import (
    MemoryContext,
    build_memory_context,
    check_context_compatibility,
    normalize_task,
    task_key,
)
from app.memory.service import TaskMemoryService
from app.memory.store import TaskMemoryStore
from app.schemas.enums import MemoryMatchType, MemoryStatus

VALIDATION = {
    "passed": True,
    "score": 1.0,
    "checks": [{"name": "deliverable_exists_sales_chart.png", "passed": True, "detail": "ok"}],
    "failures": [],
    "explanation": "verified",
    "is_false_success": False,
}


def _context(**overrides) -> MemoryContext:
    base = build_memory_context(workspace=None)
    return MemoryContext(
        project_key=overrides.get("project_key", base.project_key),
        language=overrides.get("language", base.language),
        runtime_version=overrides.get("runtime_version", base.runtime_version),
        dependencies=tuple(overrides.get("dependencies", ())),
        constraints=overrides.get("constraints", base.constraints),
        input_files=tuple(overrides.get("input_files", ())),
    )


# --------------------------------------------------------------------- keys
def test_normalization_is_stable_but_preserves_meaning():
    a = "Analyze sales.csv, calculate monthly revenue, and generate sales_chart.png"
    b = "  analyze   SALES.csv, calculate monthly revenue, and generate sales_chart.png.  "
    assert normalize_task(a) == normalize_task(b)
    assert task_key(a) == task_key(b)
    # Deterministic and collision-free for genuinely different tasks
    assert task_key(a) != task_key("Analyze sales.csv and generate sales_chart.png")
    assert task_key(a) == task_key(a)
    assert normalize_task("") == ""


def test_normalization_does_not_collapse_word_order():
    assert normalize_task("plot revenue by month") != normalize_task("plot month by revenue")


# ---------------------------------------------------------- context gates
def test_identical_context_is_compatible():
    ctx = _context(dependencies=("pandas",))
    ok, reasons = check_context_compatibility(ctx, ctx)
    assert ok is True
    assert reasons == []


def test_project_identity_mismatch_rejected():
    stored = _context(project_key="project-a")
    current = _context(project_key="project-b")
    ok, reasons = check_context_compatibility(stored, current)
    assert ok is False
    assert any("project mismatch" in r for r in reasons)


def test_runtime_and_language_mismatch_rejected():
    current = _context()
    ok, reasons = check_context_compatibility(_context(runtime_version="2.7"), current)
    assert ok is False and any("runtime mismatch" in r for r in reasons)

    ok, reasons = check_context_compatibility(_context(language="node"), current)
    assert ok is False and any("language mismatch" in r for r in reasons)


def test_missing_dependency_rejected():
    stored = _context(dependencies=("pandas", "definitely_not_installed_pkg_xyz"))
    ok, reasons = check_context_compatibility(stored, _context())
    assert ok is False
    assert any("dependencies unavailable" in r for r in reasons)


def test_network_policy_mismatch_rejected():
    base = build_memory_context(workspace=None)
    stricter = dict(base.constraints, network_policy="ALLOWLIST")
    ok, reasons = check_context_compatibility(_context(constraints=stricter), _context())
    assert ok is False
    assert any("network policy mismatch" in r for r in reasons)


def test_stricter_resource_limits_rejected():
    base = build_memory_context(workspace=None)
    stored = dict(base.constraints, max_execution_time=120, max_memory_mb=1024)
    ok, reasons = check_context_compatibility(_context(constraints=stored), _context())
    assert ok is False
    assert any("execution time limit is stricter" in r for r in reasons)
    assert any("memory limit is stricter" in r for r in reasons)


def test_input_file_hash_mismatch_rejected():
    stored = _context(input_files=({"filename": "sales.csv", "sha256": "aaa"},))
    same = _context(input_files=({"filename": "sales.csv", "sha256": "aaa"},))
    different = _context(input_files=({"filename": "sales.csv", "sha256": "bbb"},))
    missing = _context()

    assert check_context_compatibility(stored, same)[0] is True
    ok, reasons = check_context_compatibility(stored, different)
    assert ok is False and any("input files differ" in r for r in reasons)
    ok, _ = check_context_compatibility(stored, missing)
    assert ok is False


# ------------------------------------------------------------- persistence
@pytest.mark.asyncio
async def test_unvalidated_solution_is_never_stored():
    await init_db()
    async with AsyncSessionLocal() as session:
        service = TaskMemoryService(session=session)
        saved = await service.save_solution(
            prompt="unvalidated task",
            context=_context(),
            plan={},
            source_code="print('hi')",
            validation={"passed": False, "is_false_success": True, "score": 0.0},
        )
        assert saved is None
        rows = (await session.execute(select(TaskMemoryModel))).scalars().all()
        assert rows == []


@pytest.mark.asyncio
async def test_validated_solution_is_stored_and_deduplicated():
    await init_db()
    ctx = _context(dependencies=("pandas",))
    async with AsyncSessionLocal() as session:
        service = TaskMemoryService(session=session)
        first = await service.save_solution(
            prompt="dedupe me",
            context=ctx,
            plan={"goal": "g"},
            source_code="print('v1')",
            validation=VALIDATION,
        )
        assert first is not None

        second = await service.save_solution(
            prompt="DEDUPE  me ",
            context=ctx,
            plan={"goal": "g"},
            source_code="print('v2')",
            validation=dict(VALIDATION, score=0.95),
        )

        assert second is not None and second.id == first.id
        rows = (await session.execute(select(TaskMemoryModel))).scalars().all()
        assert len(rows) == 1  # no duplicate for same task + compatible context
        assert rows[0].source_code == "print('v2')"
        assert rows[0].status == MemoryStatus.VALIDATED.value


@pytest.mark.asyncio
async def test_mark_stale_keeps_row_but_blocks_reuse():
    await init_db()
    ctx = _context()
    async with AsyncSessionLocal() as session:
        service = TaskMemoryService(session=session)
        entry = await service.save_solution(
            prompt="stale me",
            context=ctx,
            plan={},
            source_code="print('x')",
            validation=VALIDATION,
        )
        await service.mark_stale(entry.id, "no longer produces the chart")

        store = TaskMemoryStore(session)
        refreshed = await store.get(entry.id)
        assert refreshed.status == MemoryStatus.STALE.value
        assert refreshed.failure_count == 1
        assert "chart" in refreshed.last_failure_reason

        decision = await service.lookup("stale me", ctx)
        assert decision.reused is False
        assert any("not a validated solution" in r for r in decision.reasons)


@pytest.mark.asyncio
async def test_lookup_returns_exact_match_and_updates_usage():
    await init_db()
    ctx = _context()
    async with AsyncSessionLocal() as session:
        service = TaskMemoryService(session=session)
        entry = await service.save_solution(
            prompt="reuse me",
            context=ctx,
            plan={"expected_outputs": []},
            source_code="print('x')",
            validation=VALIDATION,
        )
        decision = await service.lookup("  Reuse   ME. ", ctx)
        assert decision.reused is True
        assert decision.match_type == MemoryMatchType.EXACT.value
        assert decision.entry_id == entry.id

        await service.touch_reuse(entry.id)
        await service.touch_reuse(entry.id)
        refreshed = await TaskMemoryStore(session).get(entry.id)
        assert refreshed.reuse_count == 2
        assert refreshed.last_used_at is not None


# ------------------------------------------------------------ similarity rule
@pytest.mark.asyncio
async def test_near_duplicate_requires_similarity_threshold_and_context(monkeypatch):
    await init_db()
    ctx = _context()
    async with AsyncSessionLocal() as session:
        service = TaskMemoryService(session=session)
        await service.save_solution(
            prompt="plot a monthly sales chart from sales.csv",
            context=ctx,
            plan={},
            source_code="print('x')",
            validation=VALIDATION,
        )

        near_prompt = "plot a monthly sales chart from sales.csv please"

        # No supported similarity mechanism -> exact matching only.
        decision = await service.lookup(near_prompt, ctx)
        assert decision.reused is False
        assert any("no semantic-similarity mechanism" in r for r in decision.reasons)

        # With an injected local matcher below the 0.92 threshold -> still no reuse.
        monkeypatch.setattr(settings, "MEMORY_SEMANTIC_REUSE_ENABLED", True)
        below = TaskMemoryService(session=session, similarity_fn=lambda a, b: 0.91)
        assert (await below.lookup(near_prompt, ctx)).reused is False

        # At/above threshold and compatible context -> reuse.
        above = TaskMemoryService(session=session, similarity_fn=lambda a, b: 0.95)
        decision = await above.lookup(near_prompt, ctx)
        assert decision.reused is True
        assert decision.match_type == MemoryMatchType.SEMANTIC.value
        assert decision.similarity >= settings.MEMORY_MIN_SIMILARITY

        # Similar similarity but incompatible context -> no reuse.
        monkeypatch.setattr(settings, "PROJECT_KEY", "another-project")
        incompatible_ctx = _context(project_key="another-project")
        decision = await above.lookup(near_prompt, incompatible_ctx)
        assert decision.reused is False


# ------------------------------------------------------------------ tokens
def test_token_estimate_requires_reported_usage():
    service = TaskMemoryService()
    assert service.estimate_tokens_saved(type("E", (), {"generation_tokens": 0})()) is None
    assert service.estimate_tokens_saved(type("E", (), {"generation_tokens": None})()) is None
    assert service.estimate_tokens_saved(type("E", (), {"generation_tokens": 812})()) == 812
