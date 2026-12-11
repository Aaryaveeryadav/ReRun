"""Ollama LLM Provider — local models over HTTP, no API key required."""
import json
from typing import Any, Dict, Optional

import httpx

from app.core.config import settings
from app.llm.base import BaseLLMProvider, LLMResponse


class OllamaProvider(BaseLLMProvider):
    """Talks to a local Ollama server (``ollama serve``).

    Kept dependency-free on purpose: httpx is already required by the other
    providers, and the endpoint is a plain JSON POST.
    """

    def __init__(self, base_url: Optional[str] = None, model: Optional[str] = None):
        self.base_url = (
            base_url or getattr(settings, "OLLAMA_BASE_URL", None) or "http://localhost:11434"
        ).rstrip("/")
        self.model = model or settings.LLM_MODEL or "qwen2.5-coder:7b"

    async def complete(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }

        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = (data.get("message") or {}).get("content", "")
        tokens = int(data.get("eval_count") or 0) + int(data.get("prompt_eval_count") or 0)
        return LLMResponse(content=content, model=self.model, tokens_used=tokens, raw=data)

    async def complete_structured(
        self,
        prompt: str,
        schema: Optional[Dict[str, Any]] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.1,
    ) -> LLMResponse:
        system = (system_prompt or "") + "\nYou MUST respond strictly in valid JSON format."
        if schema:
            system += f"\nThe JSON must match this schema: {json.dumps(schema)}"
        res = await self.complete(prompt, system_prompt=system, temperature=temperature)
        try:
            text = res.content.strip()
            if text.startswith("```"):
                text = text.split("\n", 1)[-1]
                if text.rstrip().endswith("```"):
                    text = text.rsplit("```", 1)[0]
            res.structured = json.loads(text.strip())
        except Exception:
            res.structured = {"raw_output": res.content}
        return res
