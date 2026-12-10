"""Full path: upload a CSV, run a task, prove the sandbox read the real data."""
import asyncio
import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings

CSV_BYTES = (
    b"date,region,revenue\n"
    b"2026-01-05,North,1200\n"
    b"2026-01-18,South,800\n"
    b"2026-02-02,North,1500\n"
    b"2026-02-20,East,950\n"
)
#: Numbers that exist only in the upload: if they appear in the output, the
#: sandbox really read the user's file instead of inventing sample data.
UPLOAD_ONLY_VALUES = (b"1200", b"800", b"1500", b"950")


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(settings, "ARTIFACTS_DIR", tmp_path / "artifacts")
    monkeypatch.setattr(settings, "WORKSPACE_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_FALLBACK_FOR_TESTING", True)
    yield


@pytest.fixture
async def client():
    from app.main import app
    from app.database.session import init_db

    await init_db()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", timeout=120
    ) as http:
        yield http


async def _wait_for_terminal(client, task_id, tries=90):
    for _ in range(tries):
        payload = (await client.get(f"/api/tasks/{task_id}")).json()
        if payload["state"] in ("COMPLETED", "FAILED", "BLOCKED"):
            return payload
        await asyncio.sleep(0.5)
    return payload


@pytest.mark.asyncio
async def test_task_reads_the_uploaded_file_end_to_end(client):
    upload = (
        await client.post(
            "/api/uploads", files={"file": ("my sales 2026.csv", CSV_BYTES, "text/csv")}
        )
    ).json()
    assert upload["profile"]["row_count"] == 4

    created = await client.post(
        "/api/tasks",
        json={
            "prompt": "Analyze my_sales_2026.csv, calculate monthly revenue, "
                      "and generate sales_chart.png",
            "upload_ids": [upload["upload_id"]],
        },
    )
    assert created.status_code == 202
    task = await _wait_for_terminal(client, created.json()["task_id"])

    assert task["state"] == "COMPLETED", task.get("error_message")
    assert task["validation_passed"] is True

    # The generated program must reference the staged input...
    assert "inputs/my_sales_2026.csv" in (task["latest_code"] or "")
    # ...no fabricated sample data may sneak in...
    assert "sample_data" not in (task["latest_code"] or "")

    # ...and the input itself is never reported as a deliverable.
    artifact_names = {a["filename"] for a in task["artifacts"]}
    assert "my_sales_2026.csv" not in artifact_names
    assert "sales_chart.png" in artifact_names

    summary = (Path(settings.ARTIFACTS_DIR) / task["task_id"] / "summary.csv")
    assert summary.exists()
    values = summary.read_bytes()
    assert any(value in values for value in UPLOAD_ONLY_VALUES)

    # The workspace kept the input read-only.
    staged = Path(settings.WORKSPACE_DIR) / task["task_id"] / "inputs" / "my_sales_2026.csv"
    assert staged.exists()
    assert staged.stat().st_mode & 0o777 == 0o444


@pytest.mark.asyncio
async def test_task_detail_exposes_inputs_runs_and_verification(client):
    upload = (
        await client.post("/api/uploads", files={"file": ("sales.csv", CSV_BYTES, "text/csv")})
    ).json()
    task = (
        await client.post(
            "/api/tasks",
            json={
                "prompt": "Analyze sales.csv and generate sales_chart.png",
                "upload_ids": [upload["upload_id"]],
            },
        )
    ).json()
    detail = await _wait_for_terminal(client, task["task_id"])

    # Inputs are attached to the task without leaking their location.
    assert [u["filename"] for u in detail["uploads"]] == ["sales.csv"]
    assert "storage_path" not in json.dumps(detail["uploads"])

    # Every sandbox attempt is recorded, not just the last state string.
    assert detail["executions"], "no execution records were persisted"
    assert detail["executions"][0]["exit_code"] == 0
    assert detail["executions"][0]["duration_ms"] >= 0

    # Verification gives a score and any failures, separately from the exit code.
    assert detail["validation_passed"] is True
    assert detail["validation_score"] == 1.0
    assert detail["validation_failures"] == []
