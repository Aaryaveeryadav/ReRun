"""Runtime provider configuration ("bring your own API key") endpoints.

A self-hosted user often cannot find the `.env` file, so this router exposes the
same configuration over HTTP. It is deliberately narrow:

* reading is open (the UI needs to render current state, and it contains no
  secrets — only whether a key is present);
* every mutation, and the connection probe, requires ``X-Rerun-Admin-Token`` to
  match ``RERUN_ADMIN_TOKEN``; when that variable is unset the endpoints are
  disabled rather than open;
* keys are held in process memory only and are never echoed back.
"""
from __future__ import annotations

import asyncio
import secrets
import time
from typing import Optional
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.core.config import settings
from app.llm.factory import llm_status
from app.llm.gemini_provider import GeminiProvider
from app.llm.mock_provider import MockLLMProvider
from app.llm.ollama_provider import OllamaProvider
from app.llm.openai_provider import OpenAIProvider
from app.llm.runtime_config import (
    KEYED_PROVIDERS,
    SUPPORTED_PROVIDERS,
    clear_runtime_config,
    get_runtime_config,
    normalise_provider,
    redact_secrets,
    set_runtime_config,
)

router = APIRouter(prefix="/settings", tags=["settings"])

PROVIDER_CATALOG = [
    {
        "id": "openai",
        "label": "OpenAI",
        "needs_key": True,
        "default_model": "gpt-4.1-mini",
        "default_base_url": "https://api.openai.com/v1",
        "keys_url": "https://platform.openai.com/api-keys",
    },
    {
        "id": "gemini",
        "label": "Google Gemini",
        "needs_key": True,
        "default_model": "gemini-3.6-flash",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
        "keys_url": "https://aistudio.google.com/app/apikey",
    },
    {
        "id": "ollama",
        "label": "Ollama (local server, no key)",
        "needs_key": False,
        "default_model": "qwen2.5-coder:7b",
        "default_base_url": "http://localhost:11434",
        "keys_url": "https://ollama.com/download",
    },
    {
        "id": "mock",
        "label": "Mock (offline templates, no model)",
        "needs_key": False,
        "default_model": None,
        "default_base_url": None,
        "keys_url": None,
    },
]

# A probe performs a real, billable model call; keep it from being used as a
# request amplifier.
_PROBE_MIN_INTERVAL_S = 2.0
_last_probe_at = 0.0


class ProviderConfigRequest(BaseModel):
    provider: str = Field(description="mock, openai, gemini or ollama")
    api_key: Optional[str] = Field(default=None, description="Never stored on disk.")
    model: Optional[str] = None
    base_url: Optional[str] = Field(
        default=None, description="Override for proxies/Azure/OpenAI-compatible servers."
    )


def _admin_token() -> Optional[str]:
    return (getattr(settings, "RERUN_ADMIN_TOKEN", None) or "").strip() or None


def _require_admin(token: Optional[str]) -> None:
    expected = _admin_token()
    if not expected:
        raise HTTPException(
            status_code=403,
            detail=(
                "Runtime configuration is disabled on this backend. Set RERUN_ADMIN_TOKEN "
                "in the backend environment (or .env) and restart to enable it, then reload "
                "this page."
            ),
        )
    if not token or not secrets.compare_digest(token.strip(), expected):
        raise HTTPException(status_code=403, detail="Admin token missing or incorrect.")


def _validate_base_url(base_url: Optional[str]) -> Optional[str]:
    """Keeps the probe from being pointed at arbitrary schemes/hosts."""
    if not base_url:
        return None
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Base URL must be an http(s) URL.")
    host = (parsed.hostname or "").lower()
    loopback = host in ("localhost", "127.0.0.1", "::1")
    if parsed.scheme == "http" and not loopback:
        raise HTTPException(status_code=400, detail="Use https:// for remote base URLs.")
    if loopback and str(getattr(settings, "ENVIRONMENT", "")).lower() in ("production", "prod"):
        raise HTTPException(
            status_code=400, detail="Loopback base URLs are not allowed in production."
        )
    return base_url.rstrip("/")


def _env_key_present() -> bool:
    provider = normalise_provider(settings.LLM_PROVIDER)
    if provider == "openai":
        return bool(settings.OPENAI_API_KEY or settings.LLM_API_KEY)
    if provider == "gemini":
        return bool(settings.GEMINI_API_KEY or settings.LLM_API_KEY)
    if provider == "ollama":
        return True
    return False


def _state() -> dict:
    runtime = get_runtime_config()
    status = llm_status()
    editable = _admin_token() is not None
    return {
        "active": {
            **status,
            "source": "runtime" if runtime is not None else "env",
            "key_present": bool(runtime.api_key) if runtime else _env_key_present(),
        },
        "runtime_override": runtime.public() if runtime else None,
        "env": {
            "provider": normalise_provider(settings.LLM_PROVIDER),
            "model": settings.LLM_MODEL,
            "key_present": _env_key_present(),
        },
        "editable": editable,
        "editable_reason": None
        if editable
        else (
            "This backend has no RERUN_ADMIN_TOKEN set, so keys can only come from its "
            "environment. That is the safe default: it means nobody who can load the page "
            "can replace the model server-side."
        ),
        "providers": PROVIDER_CATALOG,
    }


@router.get("/provider")
async def get_provider_settings():
    """Current provider, where it comes from, and whether it can be edited."""
    return _state()


@router.put("/provider")
async def update_provider_settings(
    payload: ProviderConfigRequest,
    x_rerun_admin_token: Optional[str] = Header(default=None, alias="X-Rerun-Admin-Token"),
):
    """Installs an in-memory credential override for this backend process."""
    _require_admin(x_rerun_admin_token)

    provider = normalise_provider(payload.provider)
    if provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported provider '{payload.provider}'. Choose one of: "
            + ", ".join(SUPPORTED_PROVIDERS),
        )
    if provider in KEYED_PROVIDERS and not (payload.api_key or "").strip():
        raise HTTPException(
            status_code=400, detail=f"An API key is required for {provider}."
        )

    base_url = _validate_base_url((payload.base_url or "").strip() or None)
    model = (payload.model or "").strip() or None

    try:
        config = set_runtime_config(
            provider=provider,
            api_key=(payload.api_key or "").strip() or None,
            model=model,
            base_url=base_url,
        )
    except ValueError as exc:  # pragma: no cover - guarded above
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "runtime_override": config.public(),
        "active": llm_status(),
        "persisted": False,
        "note": (
            "Applied to this running backend immediately; tasks submitted from now on use it. "
            "It is not written to disk — export a .env file for a permanent setup, or re-enter "
            "it after a restart."
        ),
    }


@router.delete("/provider")
async def reset_provider_settings(
    x_rerun_admin_token: Optional[str] = Header(default=None, alias="X-Rerun-Admin-Token"),
):
    """Drops the override and falls back to the backend's environment."""
    _require_admin(x_rerun_admin_token)
    cleared = clear_runtime_config()
    return {"cleared": cleared, "active": llm_status(), "source": "env"}


def _probe_provider(payload: ProviderConfigRequest):
    provider = normalise_provider(payload.provider)
    if provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported provider '{payload.provider}'. Choose one of: "
            + ", ".join(SUPPORTED_PROVIDERS),
        )
    key = (payload.api_key or "").strip() or None
    model = (payload.model or "").strip() or None
    base_url = _validate_base_url((payload.base_url or "").strip() or None)

    if provider == "mock":
        return MockLLMProvider()
    if provider == "ollama":
        return OllamaProvider(base_url=base_url, model=model)
    if not key:
        raise HTTPException(status_code=400, detail=f"An API key is required for {provider}.")
    if provider == "openai":
        return OpenAIProvider(api_key=key, model=model, base_url=base_url)
    return GeminiProvider(api_key=key, model=model, base_url=base_url)


@router.post("/provider/test")
async def test_provider_credentials(
    payload: ProviderConfigRequest,
    x_rerun_admin_token: Optional[str] = Header(default=None, alias="X-Rerun-Admin-Token"),
):
    """Makes one small, real model call with the supplied credentials.

    Returns ``ok: false`` with the provider's own message when the credentials or
    the network path are wrong — a saved-but-unverified key is exactly the
    surprise this endpoint exists to prevent.
    """
    _require_admin(x_rerun_admin_token)

    global _last_probe_at
    now = time.monotonic()
    if now - _last_probe_at < _PROBE_MIN_INTERVAL_S:
        raise HTTPException(
            status_code=429, detail="Wait a moment before testing another key."
        )
    _last_probe_at = now

    provider_impl = _probe_provider(payload)
    key = (payload.api_key or "").strip() or None
    started = time.perf_counter()

    try:
        response = await asyncio.wait_for(
            provider_impl.complete(
                "Reply with the single word OK.", max_tokens=16, temperature=0.0
            ),
            timeout=min(float(getattr(settings, "LLM_TIMEOUT", 60) or 60), 30.0),
        )
    except asyncio.TimeoutError:
        return {
            "ok": False,
            "error": "The provider did not answer in time. Check the key, the model name and outbound network access.",
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }
    except httpx.HTTPStatusError as exc:
        # httpx's own message is opaque; the provider's body usually names the
        # real problem ("incorrect API key", "model not found", quota, ...).
        detail = ""
        try:
            body = exc.response.json()
            detail = (
                (body.get("error") or {}).get("message")
                if isinstance(body.get("error"), dict)
                else body.get("error") or body.get("message") or ""
            )
        except Exception:  # noqa: BLE001 - non-JSON error bodies are fine
            detail = exc.response.text[:200] if exc.response.text else ""
        return {
            "ok": False,
            "error": redact_secrets(
                f"HTTP {exc.response.status_code}: {detail}" if detail
                else f"HTTP {exc.response.status_code} from the provider.",
                key,
            ),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }
    except Exception as exc:  # noqa: BLE001 - surfaced verbatim (redacted) to the operator
        return {
            "ok": False,
            "error": redact_secrets(f"{type(exc).__name__}: {exc}", key),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    reply = (response.content or "").strip()
    return {
        "ok": True,
        "model": getattr(response, "model", None) or payload.model,
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "tokens": getattr(response, "tokens_used", 0) or 0,
        "reply": redact_secrets(reply[:120], key),
    }
