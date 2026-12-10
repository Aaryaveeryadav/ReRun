"""Guards for runtime defaults that decide whether a fresh checkout works.

These are the configuration traps that used to make a clean install fail at the
first task: a hosted LLM provider selected by default without credentials, and a
sandbox that silently degraded without saying so.
"""
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.llm.factory import llm_status


def test_default_llm_provider_works_without_credentials():
    """The shipped default must run offline; hosted providers are opt-in."""
    assert settings.LLM_PROVIDER == "mock"
    assert llm_status()["ready"] is True


def test_llm_status_reports_missing_keys(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    monkeypatch.setattr(settings, "LLM_API_KEY", None)
    status = llm_status()
    assert status["ready"] is False
    assert "GEMINI_API_KEY" in status["reason"]

    monkeypatch.setattr(settings, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    monkeypatch.setattr(settings, "LLM_API_KEY", None)
    status = llm_status()
    assert status["ready"] is False
    assert "OPENAI_API_KEY" in status["reason"]


def test_llm_status_accepts_configured_keys(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    assert llm_status() == {"provider": "openai", "ready": True, "reason": None}


def test_llm_status_flags_unknown_provider(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mystery-model")
    status = llm_status()
    assert status["ready"] is False
    assert "unknown provider" in status["reason"]


@pytest.mark.asyncio
async def test_health_reports_sandbox_and_llm_state():
    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/health")
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["status"] == "healthy"
    # docker_available must reflect reality, not the fallback flag.
    assert payload["docker_available"] == payload["sandbox"]["docker_available"]
    assert payload["sandbox"]["runner"] in {"docker", "local_isolated_fallback", "unavailable"}
    assert payload["sandbox"]["image"] == settings.DOCKER_IMAGE
    assert payload["sandbox"]["limits"]["max_memory_mb"] == settings.MAX_MEMORY_MB
    assert payload["llm"]["provider"] == settings.LLM_PROVIDER.lower()
