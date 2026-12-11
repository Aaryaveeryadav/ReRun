"""Factory for instantiating configured LLM Providers."""
from app.core.config import settings
from app.llm.base import BaseLLMProvider
from app.llm.gemini_provider import GeminiProvider
from app.llm.mock_provider import MockLLMProvider
from app.llm.ollama_provider import OllamaProvider
from app.llm.openai_provider import OpenAIProvider


def llm_status() -> dict:
    """Describes the configured provider and whether it can authenticate.

    Used by ``/health`` and at startup so a missing API key is visible before the
    first task fails with an opaque provider error.
    """
    provider = (settings.LLM_PROVIDER or "mock").lower()
    if provider == "mock":
        return {"provider": provider, "ready": True, "reason": None}
    if provider == "ollama":
        # No key needed, but a local server must be reachable.
        base = getattr(settings, "OLLAMA_BASE_URL", None) or "http://localhost:11434"
        return {
            "provider": provider,
            "ready": True,
            "reason": f"expects an Ollama server at {base}",
        }

    if provider == "openai":
        key = settings.OPENAI_API_KEY or settings.LLM_API_KEY
        env_var = "OPENAI_API_KEY"
    elif provider in ("gemini", "google"):
        key = settings.GEMINI_API_KEY or settings.LLM_API_KEY
        env_var = "GEMINI_API_KEY"
    else:
        return {
            "provider": provider,
            "ready": False,
            "reason": f"unknown provider '{provider}'; expected mock, openai or gemini",
        }

    if not key:
        return {
            "provider": provider,
            "ready": False,
            "reason": f"{env_var} is not set; set it or use LLM_PROVIDER=mock",
        }
    return {"provider": provider, "ready": True, "reason": None}


def get_llm_provider(provider_type: str = None) -> BaseLLMProvider:
    """Returns the requested or globally configured LLM provider."""
    ptype = (provider_type or settings.LLM_PROVIDER).lower()

    if ptype == "openai":
        return OpenAIProvider()
    elif ptype in ("gemini", "google"):
        return GeminiProvider()
    elif ptype == "ollama":
        return OllamaProvider()
    elif ptype == "mock":
        return MockLLMProvider()
    else:
        # Default fallback to deterministic mock provider
        return MockLLMProvider()
