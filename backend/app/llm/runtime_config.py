"""Runtime (in-memory) LLM credential override.

The provider is normally configured through environment variables, but a
self-hosting user cannot always locate or create the `.env` file. This module
lets an administrator submit a key through the settings panel instead.

Guarantees:

* the key lives in **process memory only** — never on disk, in the database, or
  in logs;
* no endpoint returns the key (only whether one is present);
* clearing the override returns the backend to its `.env` configuration;
* a restart drops the override, which is why the UI also offers an export of the
  equivalent `.env` lines for a permanent setup.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

SUPPORTED_PROVIDERS = ("mock", "openai", "gemini", "ollama")
KEYED_PROVIDERS = ("openai", "gemini")
PROVIDER_ALIASES = {"google": "gemini", "google-gemini": "gemini"}


def normalise_provider(value: Optional[str]) -> str:
    """Lower-cases a provider name and folds aliases onto canonical ids."""
    name = (value or "").strip().lower()
    return PROVIDER_ALIASES.get(name, name)


@dataclass(frozen=True)
class RuntimeProviderConfig:
    provider: str
    api_key: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    updated_at: str = ""

    def public(self) -> dict:
        """Serialisable view with no secret material in it."""
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "key_present": bool(self.api_key),
            "updated_at": self.updated_at,
        }


_lock = threading.Lock()
_config: Optional[RuntimeProviderConfig] = None


def get_runtime_config() -> Optional[RuntimeProviderConfig]:
    """Returns the active override, or None when the environment decides."""
    return _config


def set_runtime_config(
    provider: str,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
) -> RuntimeProviderConfig:
    """Installs an override. Raises ValueError for an unsupported provider."""
    canonical = normalise_provider(provider)
    if canonical not in SUPPORTED_PROVIDERS:
        raise ValueError(
            f"unsupported provider '{provider}'; expected one of {', '.join(SUPPORTED_PROVIDERS)}"
        )
    config = RuntimeProviderConfig(
        provider=canonical,
        api_key=(api_key or None),
        model=(model or None),
        base_url=(base_url.rstrip("/") if base_url else None),
        updated_at=datetime.now(timezone.utc).isoformat(),
    )
    global _config
    with _lock:
        _config = config
    return config


def clear_runtime_config() -> bool:
    """Drops the override. Returns True when something was actually cleared."""
    global _config
    with _lock:
        had_override = _config is not None
        _config = None
    return had_override


def redact_secrets(text: str, *secrets: Optional[str]) -> str:
    """Removes credentials from text that is about to leave the process.

    Provider errors occasionally echo the request URL or authorization header,
    so anything user-supplied is scrubbed before it reaches a response body.
    """
    cleaned = str(text or "")
    for secret in secrets:
        if not secret or len(secret) < 6:
            continue
        cleaned = cleaned.replace(secret, "***")
        # Providers often echo a trailing fragment ("...provided: abcd1234");
        # scrub that too so a screenshot of the error cannot leak key material.
        if len(secret) >= 12:
            cleaned = cleaned.replace(secret[-8:], "***")
    return cleaned
