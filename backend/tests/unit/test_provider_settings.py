"""Provider settings: runtime credential override and its admin gate.

The feature exists because a self-hosting user cannot always find the `.env`
file. These tests pin the properties that make it safe: mutations require the
admin token, keys never come back out, and an override beats the environment
without disturbing the explicit per-agent provider argument.
"""
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.llm.base import LLMResponse
from app.llm.factory import get_llm_provider, llm_status
from app.llm.mock_provider import MockLLMProvider
from app.llm.openai_provider import OpenAIProvider
from app.llm.runtime_config import (
    clear_runtime_config,
    get_runtime_config,
    redact_secrets,
    set_runtime_config,
)

ADMIN = "test-admin-token"


@pytest.fixture(autouse=True)
def clean_override(monkeypatch):
    from app.api import settings as settings_api

    clear_runtime_config()
    # The probe throttle is process-wide; give every test a fresh window.
    monkeypatch.setattr(settings_api, "_last_probe_at", 0.0)
    yield
    clear_runtime_config()


@pytest.fixture
def admin_enabled(monkeypatch):
    monkeypatch.setattr(settings, "RERUN_ADMIN_TOKEN", ADMIN)
    yield


@pytest.fixture
async def client():
    from app.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test", timeout=30) as http:
        yield http


def test_override_changes_active_provider(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")
    assert llm_status() == {"provider": "mock", "ready": True, "reason": None}

    set_runtime_config("openai", api_key="sk-runtime-key-0001", model="gpt-x")
    assert llm_status() == {"provider": "openai", "ready": True, "reason": None}

    provider = get_llm_provider()
    assert isinstance(provider, OpenAIProvider)
    assert provider.api_key == "sk-runtime-key-0001"
    assert provider.model == "gpt-x"

    clear_runtime_config()
    assert isinstance(get_llm_provider(), MockLLMProvider)
    assert llm_status()["provider"] == "mock"


def test_explicit_provider_argument_beats_override():
    set_runtime_config("openai", api_key="sk-runtime-key-0001")
    assert isinstance(get_llm_provider("mock"), MockLLMProvider)


def test_override_reports_missing_key_as_not_ready():
    set_runtime_config("gemini", api_key=None)
    status = llm_status()
    assert status["ready"] is False
    assert "no API key" in status["reason"]


def test_redaction_removes_full_key_and_tail():
    key = "sk-abcdef1234567890"
    text = f"Authorization: Bearer {key} ... provided: {key[-8:]}"
    cleaned = redact_secrets(text, key)
    assert key not in cleaned
    assert key[-8:] not in cleaned


@pytest.mark.asyncio
async def test_get_is_open_but_reports_editability(client, monkeypatch):
    monkeypatch.setattr(settings, "RERUN_ADMIN_TOKEN", None)
    resp = await client.get("/api/settings/provider")
    assert resp.status_code == 200
    body = resp.json()
    assert body["editable"] is False
    assert "RERUN_ADMIN_TOKEN" in body["editable_reason"]
    assert {p["id"] for p in body["providers"]} == {"openai", "gemini", "ollama", "mock"}
    assert "api_key" not in body["active"]


@pytest.mark.asyncio
async def test_put_is_rejected_without_admin_token(client, admin_enabled):
    resp = await client.put(
        "/api/settings/provider",
        json={"provider": "openai", "api_key": "sk-should-not-be-saved-1"},
    )
    assert resp.status_code == 403
    assert get_runtime_config() is None

    resp = await client.put(
        "/api/settings/provider",
        json={"provider": "openai", "api_key": "sk-should-not-be-saved-1"},
        headers={"X-Rerun-Admin-Token": "wrong"},
    )
    assert resp.status_code == 403
    assert get_runtime_config() is None


@pytest.mark.asyncio
async def test_put_requires_admin_token_to_be_configured_at_all(client, monkeypatch):
    monkeypatch.setattr(settings, "RERUN_ADMIN_TOKEN", None)
    resp = await client.put(
        "/api/settings/provider",
        json={"provider": "openai", "api_key": "sk-any-key-0000001"},
        headers={"X-Rerun-Admin-Token": "anything"},
    )
    assert resp.status_code == 403
    assert "disabled" in resp.json()["detail"]
    assert get_runtime_config() is None


@pytest.mark.asyncio
async def test_put_validates_provider_key_and_base_url(client, admin_enabled):
    headers = {"X-Rerun-Admin-Token": ADMIN}

    unknown = await client.put(
        "/api/settings/provider", json={"provider": "mystery"}, headers=headers
    )
    assert unknown.status_code == 400

    missing_key = await client.put(
        "/api/settings/provider", json={"provider": "openai"}, headers=headers
    )
    assert missing_key.status_code == 400

    plain_http = await client.put(
        "/api/settings/provider",
        json={
            "provider": "openai",
            "api_key": "sk-any-key-0000001",
            "base_url": "http://remote.example.com/v1",
        },
        headers=headers,
    )
    assert plain_http.status_code == 400
    assert get_runtime_config() is None


@pytest.mark.asyncio
async def test_put_stores_override_and_never_echoes_the_key(client, admin_enabled):
    secret = "sk-live-key-9876543210"
    resp = await client.put(
        "/api/settings/provider",
        json={"provider": "openai", "api_key": secret, "model": "gpt-4.1-mini"},
        headers={"X-Rerun-Admin-Token": ADMIN},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert secret not in resp.text
    assert body["persisted"] is False
    assert body["runtime_override"]["key_present"] is True
    assert body["active"] == {"provider": "openai", "ready": True, "reason": None}

    state = await client.get("/api/settings/provider")
    assert secret not in state.text
    assert state.json()["active"]["source"] == "runtime"

    health = await client.get("/health")
    assert health.json()["llm"]["provider"] == "openai"

    cleared = await client.delete(
        "/api/settings/provider", headers={"X-Rerun-Admin-Token": ADMIN}
    )
    assert cleared.status_code == 200
    assert get_runtime_config() is None


@pytest.mark.asyncio
async def test_delete_also_requires_the_token(client, admin_enabled):
    set_runtime_config("mock")
    resp = await client.delete("/api/settings/provider")
    assert resp.status_code == 403
    assert get_runtime_config() is not None


@pytest.mark.asyncio
async def test_probe_reports_provider_error_without_leaking_key(client, admin_enabled, monkeypatch):
    secret = "sk-bad-key-1234567890"

    async def fail(self, *args, **kwargs):
        raise RuntimeError(f"401 Unauthorized for key {secret}")

    monkeypatch.setattr(OpenAIProvider, "complete", fail)

    resp = await client.post(
        "/api/settings/provider/test",
        json={"provider": "openai", "api_key": secret},
        headers={"X-Rerun-Admin-Token": ADMIN},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert secret not in resp.text
    assert "401" in body["error"]


@pytest.mark.asyncio
async def test_probe_success_returns_real_model_output(client, admin_enabled, monkeypatch):
    seen = {}

    async def ok(self, prompt, system_prompt=None, temperature=0.2, max_tokens=4096):
        seen["model"] = self.model
        seen["max_tokens"] = max_tokens
        return LLMResponse(content="OK", model=self.model, tokens_used=3)

    monkeypatch.setattr(OpenAIProvider, "complete", ok)

    resp = await client.post(
        "/api/settings/provider/test",
        json={"provider": "openai", "api_key": "sk-good-key-1234567", "model": "gpt-4.1-mini"},
        headers={"X-Rerun-Admin-Token": ADMIN},
    )
    body = resp.json()
    assert resp.status_code == 200 and body["ok"] is True
    assert body["reply"] == "OK"
    assert body["model"] == "gpt-4.1-mini"
    assert seen["max_tokens"] <= 16
