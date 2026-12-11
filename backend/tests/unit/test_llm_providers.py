"""Provider selection must match what the health endpoint promises."""
import pytest

from app.core.config import settings
from app.llm.factory import get_llm_provider, llm_status


@pytest.mark.parametrize(
    "provider,expected_class",
    [("mock", "MockLLMProvider"), ("openai", "OpenAIProvider"), ("gemini", "GeminiProvider"),
     ("ollama", "OllamaProvider"), ("google", "GeminiProvider")],
)
def test_every_advertised_provider_is_constructed(monkeypatch, provider, expected_class):
    """A provider listed in the docs must not silently degrade to the mock."""
    monkeypatch.setattr(settings, "LLM_PROVIDER", provider)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")

    instance = get_llm_provider()
    assert type(instance).__name__ == expected_class


def test_missing_key_is_reported_not_hidden(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    monkeypatch.setattr(settings, "LLM_API_KEY", None)

    status = llm_status()
    assert status["ready"] is False
    assert "OPENAI_API_KEY" in status["reason"]


def test_mock_needs_no_credentials(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)

    status = llm_status()
    assert status["ready"] is True
    assert status["provider"] == "mock"


@pytest.mark.asyncio
async def test_ollama_uses_the_configured_model_and_endpoint(monkeypatch):
    from app.llm.ollama_provider import OllamaProvider

    monkeypatch.setattr(settings, "LLM_MODEL", "qwen2.5-coder:7b")
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://127.0.0.1:12345")

    provider = OllamaProvider()
    assert provider.base_url == "http://127.0.0.1:12345"
    assert provider.model == "qwen2.5-coder:7b"
