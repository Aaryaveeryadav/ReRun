"""Pytest configuration ensuring deterministic test suite execution.

The suite runs against a throwaway SQLite file: tests must never write into the
developer's `rerun.db`, which powers the running dashboard.
"""
import os
import tempfile
from pathlib import Path

_TEST_DB = Path(tempfile.gettempdir()) / "rerun_pytest.db"
_TEST_DB.unlink(missing_ok=True)
# Must happen before app.core.config (and therefore the engine) is imported.
os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{_TEST_DB}")

import pytest  # noqa: E402
from sqlalchemy import delete

from app.core.config import settings


@pytest.fixture(autouse=True, scope="session")
def enforce_mock_provider_for_tests():
    """Guarantees automated test suites use deterministic mock provider."""
    original_provider = settings.LLM_PROVIDER
    settings.LLM_PROVIDER = "mock"
    yield
    settings.LLM_PROVIDER = original_provider


@pytest.fixture(autouse=True)
async def isolate_task_memory():
    """Starts every test with an empty reuse cache.

    Task memory is a persistent cache by design, so without isolation a test that
    submits the same prompt twice (or a later test reusing an earlier prompt)
    would legitimately take the reuse path and change pipeline assertions.

    Tests that exercise persistence/reuse manage their own memory rows.
    """
    from app.database.models import TaskMemoryModel
    from app.database.session import AsyncSessionLocal, init_db

    await init_db()
    async with AsyncSessionLocal() as session:
        await session.execute(delete(TaskMemoryModel))
        await session.commit()
    yield
