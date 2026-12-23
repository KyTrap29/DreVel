from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)


@dataclass(slots=True)
class LLMResult(Generic[ModelT]):
    """Výsledok volania lokálneho LLM routera."""

    content: str
    model: str
    used_fallback: bool = False
    parsed: ModelT | None = None
    error: str | None = None


class LLMRouterError(RuntimeError):
    """Vyhodí sa, ak volanie zlyhá a allow_fallback=False."""


@dataclass(slots=True)
class LLMRouterConfig:
    """Konfigurácia optimalizovaná pre lokálnu Ollamu (6 GB VRAM)."""

    base_url: str = "http://127.0.0.1:11434"
    model: str = "llama3.2:3b"
    timeout_sec: float = 30.0
    max_retries: int = 2
    retry_backoff_sec: float = 0.5
    num_ctx: int = 4096
    temperature: float = 0.1


class LLMRouter:
    """Jednotný async router pre lokálnu Ollamu s retry, timeoutom a bezpečným fallbackom."""

    def __init__(
        self,
        config: LLMRouterConfig | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config or LLMRouterConfig()
        self._external_client = client is not None
        self._client = client or httpx.AsyncClient(
            base_url=self.config.base_url,
            timeout=httpx.Timeout(self.config.timeout_sec),
        )

    async def aclose(self) -> None:
        if not self._external_client:
            await self._client.aclose()

    async def generate(
        self,
        prompt: str,
        schema: type[ModelT] | None = None,
        *,
        allow_fallback: bool = True,
        fallback_factory: Callable[[], ModelT | None] | None = None,
    ) -> LLMResult[ModelT]:
        payload: dict[str, Any] = {
            "model": self.config.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_ctx": self.config.num_ctx,
                "temperature": self.config.temperature,
            },
        }
        if schema is not None:
            payload["format"] = "json"

        last_error: Exception | None = None

        for attempt in range(self.config.max_retries + 1):
            try:
                response = await self._client.post("/api/generate", json=payload)
                response.raise_for_status()
                data = response.json()
                raw_text = str(data.get("response", "")).strip()

                parsed_obj: ModelT | None = None
                if schema is not None:
                    parsed_obj = self._parse_schema(raw_text, schema)

                return LLMResult(
                    content=raw_text,
                    model=self.config.model,
                    used_fallback=False,
                    parsed=parsed_obj,
                    error=None,
                )
            except (httpx.HTTPError, json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = exc
                logger.warning(
                    "Ollama attempt %d/%d failed: %s",
                    attempt + 1,
                    self.config.max_retries + 1,
                    exc,
                )
                if attempt < self.config.max_retries:
                    delay = self.config.retry_backoff_sec * (2**attempt)
                    await asyncio.sleep(delay)

        error_msg = f"Ollama unavailable after retries: {last_error}"
        if not allow_fallback:
            raise LLMRouterError(error_msg) from last_error

        fallback_parsed: ModelT | None = None
        if fallback_factory is not None:
            fallback_parsed = fallback_factory()

        return LLMResult(
            content="{}",
            model=self.config.model,
            used_fallback=True,
            parsed=fallback_parsed,
            error=error_msg,
        )

    @staticmethod
    def _parse_schema(raw_text: str, schema: type[ModelT]) -> ModelT:
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            lines = [line for line in cleaned.splitlines() if not line.startswith("```")]
            cleaned = "\n".join(lines).strip()
        return schema.model_validate_json(cleaned)