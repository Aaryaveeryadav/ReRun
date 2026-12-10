"""End-to-end data uploads: HTTP surface, task wiring and sandbox access."""
import asyncio
import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.database.session import AsyncSessionLocal
from app.uploads.service import UploadService
from app.uploads.storage import absolute_storage_path

CSV_BYTES = (
    b"date,region,revenue\n"
    b"2026-01-05,North,1200\n"
    b"2026-01-18,South,800\n"
    b"2026-02-02,North,1500\n"
)


@pytest.fixture(autouse=True)
def isolated_upload_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path / "uploads")
    yield


@pytest.fixture
async def client():
    from app.main import app
    from app.database.session import init_db

    await init_db()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test", timeout=60) as http:
        yield http


@pytest.mark.asyncio
async def test_upload_returns_id_and_profile_without_leaking_paths(client):
    response = await client.post(
        "/api/uploads", files={"file": ("My Sales (2026).csv", CSV_BYTES, "text/csv")}
    )
    assert response.status_code == 201

    body = response.json()
    assert body["filename"] == "My_Sales_2026.csv"       # sanitised
    assert body["size_bytes"] == len(CSV_BYTES)
    assert body["content_type"] == "text/csv"

    profile = body["profile"]
    assert [c["name"] for c in profile["columns"]] == ["date", "region", "revenue"]
    assert profile["row_count"] == 3
    assert len(profile["preview"]) <= 5

    # The browser must never learn where the file lives on disk.
    assert "/tmp" not in json.dumps(body)
    assert "storage_path" not in json.dumps(body)


@pytest.mark.asyncio
async def test_upload_rejects_unsupported_types(client):
    response = await client.post(
        "/api/uploads", files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")}
    )
    assert response.status_code == 400
    assert ".exe" in response.json()["detail"]


@pytest.mark.asyncio
async def test_upload_rejects_oversized_files(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_BYTES", 32)
    response = await client.post(
        "/api/uploads", files={"file": ("big.csv", b"a,b\n" + b"1,2\n" * 50, "text/csv")}
    )
    assert response.status_code == 413
    assert "exceeds" in response.json()["detail"]

    # Nothing partial is left behind.
    root = Path(settings.UPLOAD_DIR)
    leftovers = [p for p in root.rglob("*") if p.is_file()] if root.exists() else []
    assert leftovers == []


@pytest.mark.asyncio
async def test_traversal_filename_is_stored_inside_the_upload_root(client):
    response = await client.post(
        "/api/uploads", files={"file": ("../../../etc/notes.md", b"# hello\n", "text/markdown")}
    )
    assert response.status_code == 201
    upload_id = response.json()["upload_id"]

    async with AsyncSessionLocal() as session:
        record = await UploadService.get(upload_id, session)
    stored = absolute_storage_path(record.storage_path)
    assert Path(settings.UPLOAD_DIR).resolve() in stored.resolve().parents
    assert stored.name == "notes.md"


@pytest.mark.asyncio
async def test_upload_limits_endpoint_describes_policy(client):
    body = (await client.get("/api/uploads/limits")).json()
    assert body["max_size_bytes"] == settings.MAX_UPLOAD_SIZE_BYTES
    assert ".csv" in body["allowed_extensions"]
    assert body["xlsx_supported"] is True


@pytest.mark.asyncio
async def test_task_creation_rejects_unknown_upload_ids(client):
    response = await client.post(
        "/api/tasks",
        json={"prompt": "analyze the data", "upload_ids": ["f" * 32]},
    )
    assert response.status_code == 400
    assert "Unknown upload reference" in response.json()["detail"]


@pytest.mark.asyncio
async def test_upload_is_materialised_read_only_in_the_task_workspace(client, tmp_path):
    created = (
        await client.post("/api/uploads", files={"file": ("sales.csv", CSV_BYTES, "text/csv")})
    ).json()

    async with AsyncSessionLocal() as session:
        record = await UploadService.get(created["upload_id"], session)
        workspace = tmp_path / "task_ws"
        workspace.mkdir()
        relative = UploadService.materialize(record, workspace)

    assert relative == "inputs/sales.csv"
    materialised = workspace / relative
    assert materialised.read_bytes() == CSV_BYTES
    # Read-only for the executing program (owner still owns it, mode is 0444).
    assert materialised.stat().st_mode & 0o777 == 0o444


@pytest.mark.asyncio
async def test_upload_can_be_linked_to_a_task_and_is_listed(client):
    created = (
        await client.post("/api/uploads", files={"file": ("sales.csv", CSV_BYTES, "text/csv")})
    ).json()

    async with AsyncSessionLocal() as session:
        records = await UploadService.resolve_for_task(
            [created["upload_id"]], "task-123", session
        )
    assert records[0].task_id == "task-123"

    listing = (await client.get("/api/uploads")).json()
    assert any(item["upload_id"] == created["upload_id"] for item in listing["uploads"])


@pytest.mark.asyncio
async def test_deleting_an_upload_removes_it_from_disk(client):
    created = (
        await client.post("/api/uploads", files={"file": ("sales.csv", CSV_BYTES, "text/csv")})
    ).json()

    async with AsyncSessionLocal() as session:
        record = await UploadService.get(created["upload_id"], session)
        stored = absolute_storage_path(record.storage_path)
    assert stored.exists()

    assert (await client.delete(f"/api/uploads/{created['upload_id']}")).status_code == 200
    assert not stored.exists()
    assert (await client.get(f"/api/uploads/{created['upload_id']}")).status_code == 404


@pytest.mark.asyncio
async def test_unstageable_upload_fails_the_task_with_a_clear_message(client):
    """A file that vanished from disk must fail loudly, not be silently skipped."""
    created = (
        await client.post("/api/uploads", files={"file": ("sales.csv", CSV_BYTES, "text/csv")})
    ).json()

    async with AsyncSessionLocal() as session:
        record = await UploadService.get(created["upload_id"], session)
        absolute_storage_path(record.storage_path).unlink()

    task = (
        await client.post(
            "/api/tasks",
            json={
                "prompt": "Analyze sales.csv and generate sales_chart.png",
                "upload_ids": [created["upload_id"]],
            },
        )
    ).json()

    for _ in range(80):
        payload = (await client.get(f"/api/tasks/{task['task_id']}")).json()
        if payload["state"] in ("COMPLETED", "FAILED", "BLOCKED"):
            break
        await asyncio.sleep(0.25)

    assert payload["state"] == "FAILED"
    assert "Could not make the uploaded file" in payload["error_message"]
    assert "sales.csv" in payload["error_message"]
