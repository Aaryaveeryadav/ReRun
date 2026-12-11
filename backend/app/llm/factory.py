"""Factory for instantiating configured LLM Providers."""
from typing import Optional

from app.core.config import settings
from app.llm.base import BaseLLMProvider
from app.llm.gemini_provider import GeminiProvider
from app.llm.mock_provider import MockLLMProvider
from app.llm.ollama_provider import OllamaProvider
from app.llm.openai_provider import OpenAIProvider
from app.llm.runtime_config import RuntimeProviderConfig, get_runtime_config, normalise_provider


def _env_status() -> dict:
    """Provider state as configured by the environment/.env file."""
    provider = normalise_provider(settings.LLM_PROVIDER) or "mock"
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
    elif provider == "gemini":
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


def _override_status(config: RuntimeProviderConfig) -> dict:
    """Provider state after an admin supplied credentials in the settings panel."""
    provider = normalise_provider(config.provider)
    if provider == "mock":
        return {"provider": provider, "ready": True, "reason": None}
    if provider == "ollama":
        base = config.base_url or getattr(settings, "OLLAMA_BASE_URL", None) or "http://localhost:11434"
        return {"provider": provider, "ready": True, "reason": f"expects an Ollama server at {base}"}
    if provider in ("openai", "gemini"):
        if config.api_key:
            return {"provider": provider, "ready": True, "reason": None}
        return {
            "provider": provider,
            "ready": False,
            "reason": f"no API key was supplied for {provider}",
        }
    return {"provider": provider, "ready": False, "reason": f"unknown provider '{provider}'"}


def llm_status() -> dict:
    """Describes the configured provider and whether it can authenticate.

    Used by ``/health`` and at startup so a missing API key is visible before the
    first task fails with an opaque provider error. A key supplied at runtime
    through the settings panel takes precedence over the environment.
    """
    override = get_runtime_config()
    if override is not None:
        return _override_status(override)
    return _env_status()


def get_llm_provider(provider_type: Optional[str] = None) -> BaseLLMProvider:
    """Returns the requested or globally configured LLM provider.

    When no explicit provider is requested, a runtime override installed through
    the settings panel wins over ``settings.LLM_PROVIDER``.
    """
    override = get_runtime_config() if provider_type is None else None
    raw = provider_type or (override.provider if override else settings.LLM_PROVIDER)
    ptype = normalise_provider(raw)

    api_key = override.api_key if override else None
    model = override.model if override else None
    base_url = override.base_url if override else None

    if ptype == "openai":
        return OpenAIProvider(api_key=api_key, model=model, base_url=base_url)
    elif ptype == "gemini":
        return GeminiProvider(api_key=api_key, model=model, base_url=base_url)
    elif ptype == "ollama":
        return OllamaProvider(base_url=base_url, model=model)
    elif ptype == "mock":
        return MockLLMProvider()
    else:
        # Default fallback to deterministic mock provider
        return MockLLMProvider()
