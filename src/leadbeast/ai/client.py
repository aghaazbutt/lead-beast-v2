"""ModelClient adapters for Groq, Gemini, Ollama.

Groq is the default (openai/gpt-oss-120b per .env). Ollama is the local fallback.
Gemini is the third adapter. All implement the same async `json()` + `text()` interface.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any

import httpx

from leadbeast.core.config import get_settings
from leadbeast.core.logging import get_logger

logger = get_logger(__name__)


class ModelClient(ABC):
    name: str = ""

    @abstractmethod
    async def text(self, prompt: str, *, max_tokens: int = 1024) -> str: ...

    @abstractmethod
    async def json(self, prompt: str, *, max_tokens: int = 1024) -> dict[str, Any]: ...

    async def health(self) -> bool:
        return True


class GroqClient(ModelClient):
    name = "groq"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        s = get_settings()
        self.api_key = api_key or s.groq_api_key.get_secret_value()
        self.model = model or s.groq_model
        self.url = "https://api.groq.com/openai/v1/chat/completions"

    async def health(self) -> bool:
        return bool(self.api_key)

    async def _chat(self, prompt: str, *, max_tokens: int, response_format: dict | None = None) -> str:
        if not self.api_key:
            raise RuntimeError("groq.no_api_key")
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 0.2,
        }
        if response_format:
            body["response_format"] = response_format
        async with httpx.AsyncClient(timeout=60.0) as client:
            r = await client.post(
                self.url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=body,
            )
        if r.status_code != 200:
            raise RuntimeError(f"groq.http:{r.status_code}:{r.text[:200]}")
        data = r.json()
        return data["choices"][0]["message"]["content"]

    async def text(self, prompt: str, *, max_tokens: int = 1024) -> str:
        return await self._chat(prompt, max_tokens=max_tokens)

    async def json(self, prompt: str, *, max_tokens: int = 1024) -> dict[str, Any]:
        content = await self._chat(
            prompt + "\n\nReturn ONLY JSON, no commentary.",
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
        return json.loads(content)


class GeminiClient(ModelClient):
    name = "gemini"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        s = get_settings()
        self.api_key = api_key or s.gemini_api_key.get_secret_value()
        self.model = model or s.gemini_model

    async def health(self) -> bool:
        return bool(self.api_key)

    async def text(self, prompt: str, *, max_tokens: int = 1024) -> str:
        if not self.api_key:
            raise RuntimeError("gemini.no_api_key")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        async with httpx.AsyncClient(timeout=60.0) as client:
            r = await client.post(
                f"{url}?key={self.api_key}",
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
                },
            )
        if r.status_code != 200:
            raise RuntimeError(f"gemini.http:{r.status_code}:{r.text[:200]}")
        data = r.json()
        return data["candidates"][0]["content"]["parts"][0]["text"]

    async def json(self, prompt: str, *, max_tokens: int = 1024) -> dict[str, Any]:
        content = await self.text(
            prompt + "\n\nReturn ONLY valid JSON, no commentary.",
            max_tokens=max_tokens,
        )
        # Strip ```json fences if present
        content = content.strip()
        if content.startswith("```"):
            content = content.split("```", 2)[1]
            if content.startswith("json"):
                content = content[4:]
            content = content.strip()
        return json.loads(content)


class OllamaClient(ModelClient):
    name = "ollama"

    def __init__(self, url: str | None = None, model: str | None = None) -> None:
        s = get_settings()
        self.url = url or s.ollama_url
        self.model = model or s.ollama_model

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"{self.url}/api/tags")
            return r.status_code == 200
        except Exception:
            return False

    async def text(self, prompt: str, *, max_tokens: int = 1024) -> str:
        async with httpx.AsyncClient(timeout=120.0) as client:
            r = await client.post(
                f"{self.url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"num_predict": max_tokens, "temperature": 0.2},
                },
            )
        if r.status_code != 200:
            raise RuntimeError(f"ollama.http:{r.status_code}")
        return r.json().get("response", "")

    async def json(self, prompt: str, *, max_tokens: int = 1024) -> dict[str, Any]:
        content = await self.text(
            prompt + "\n\nReturn ONLY valid JSON.",
            max_tokens=max_tokens,
        )
        content = content.strip()
        if content.startswith("```"):
            content = content.split("```", 2)[1]
            if content.startswith("json"):
                content = content[4:]
            content = content.strip()
        return json.loads(content)


def get_model_client(name: str | None = None) -> ModelClient:
    """Return the configured ModelClient. `name` overrides LB_MODEL_CLIENT."""
    chosen = (name or get_settings().model_client).lower()
    if chosen == "groq":
        return GroqClient()
    if chosen == "gemini":
        return GeminiClient()
    if chosen == "ollama":
        return OllamaClient()
    raise ValueError(f"Unknown ModelClient {chosen!r}")
