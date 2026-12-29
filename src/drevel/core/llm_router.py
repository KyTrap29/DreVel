from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, Literal, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from drevel.core.user_paths import redact_secrets_in_text

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)
ProviderName = Literal["ollama", "openai_compatible", "gemini"]


@dataclass(slots=True)
class LLMResult(Generic[ModelT]):
    """Výsledok volania LLM routera (lokál alebo voliteľný cloud fallback)."""

    content: str
    model: str
    used_fallback: bool = False
    parsed: ModelT | None = None
    error: str | None = None
    provider: str = "ollama"
    from_cache: bool = False


class LLMRouterError(RuntimeError):
    """Vyhodí sa, ak všetky nakonfigurované providery zlyhajú a allow_fallback=False."""


@dataclass(slots=True)
class LLMRouterConfig:
    """Konfigurácia lokálneho providera (Ollama) a voliteľného cloudového fallbacku."""

    base_url: str = "http://127.0.0.1:11434"
    model: str = "llama3.2:3b"
    timeout_sec: float = 30.0
    max_retries: int = 2
    retry_backoff_sec: float = 0.5
    num_ctx: int = 4096
    temperature: float = 0.1
    provider: ProviderName = "ollama"
    api_key: str | None = None
    api_key_env: str | None = None
    cloud_fallback: LLMRouterConfig | None = None

    def resolved_api_key(self) -> str | None:
        if self.api_key:
            return self.api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env) or None
        return None


class LLMRouter:
    """Jednotný async router pre lokálnu Ollamu, voliteľný cloud fallback a TTL cache."""

    def __init__(
        self,
        config: LLMRouterConfig | None = None,
        client: httpx.AsyncClient | None = None,
        *,
        cloud_client: httpx.AsyncClient | None = None,
        cache: Any | None = None,
        cache_ttl_sec: int = 3600,
    ) -> None:
        self.config = config or LLMRouterConfig()
        self._external_client = client is not None
        self._client = client or httpx.AsyncClient(
            base_url=self.config.base_url,
            timeout=httpx.Timeout(self.config.timeout_sec),
        )
        self._external_cloud_client = cloud_client is not None
        self._cloud_client = cloud_client
        self._cache = cache
        self._cache_ttl_sec = cache_ttl_sec

    def _get_or_create_cloud_client(self, cfg: LLMRouterConfig) -> httpx.AsyncClient:
        if self._cloud_client is None:
            self._cloud_client = httpx.AsyncClient(
                base_url=cfg.base_url,
                timeout=httpx.Timeout(cfg.timeout_sec),
            )
        return self._cloud_client

    async def aclose(self) -> None:
        if not self._external_client:
            await self._client.aclose()
        if self._cloud_client is not None and not self._external_cloud_client:
            await self._cloud_client.aclose()

    def _make_cache_key(
        self,
        cfg: LLMRouterConfig,
        prompt: str,
        schema: type[BaseModel] | None,
    ) -> str:
        schema_id = f"{schema.__module__}.{schema.__qualname__}" if schema is not None else "text"
        raw = json.dumps(
            {
                "provider": cfg.provider,
                "model": cfg.model,
                "schema": schema_id,
                "temperature": cfg.temperature,
                "prompt": prompt,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return f"llm:{digest}"

    async def _invoke_with_retries(
        self,
        cfg: LLMRouterConfig,
        client: httpx.AsyncClient,
        prompt: str,
        schema: type[ModelT] | None,
    ) -> tuple[LLMResult[ModelT] | None, Exception | None]:
        last_error: Exception | None = None
        for attempt in range(cfg.max_retries + 1):
            try:
                raw_text = await self._call_provider(cfg, client, prompt, schema)
                parsed_obj: ModelT | None = None
                if schema is not None:
                    parsed_obj = self._parse_schema(raw_text, schema)
                return (
                    LLMResult(
                        content=raw_text,
                        model=cfg.model,
                        used_fallback=False,
                        parsed=parsed_obj,
                        error=None,
                        provider=cfg.provider,
                        from_cache=False,
                    ),
                    None,
                )
            except (
                httpx.HTTPError,
                json.JSONDecodeError,
                KeyError,
                IndexError,
                TypeError,
                ValidationError,
                ValueError,
            ) as exc:
                last_error = exc
                logger.warning(
                    "LLM provider '%s' attempt %d/%d failed: %s",
                    cfg.provider,
                    attempt + 1,
                    cfg.max_retries + 1,
                    redact_secrets_in_text(str(exc)),
                )
                if attempt < cfg.max_retries:
                    delay = cfg.retry_backoff_sec * (2**attempt)
                    await asyncio.sleep(delay)
        return None, last_error

    async def _call_provider(
        self,
        cfg: LLMRouterConfig,
        client: httpx.AsyncClient,
        prompt: str,
        schema: type[ModelT] | None,
    ) -> str:
        if cfg.provider == "ollama":
            payload: dict[str, Any] = {
                "model": cfg.model,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "num_ctx": cfg.num_ctx,
                    "temperature": cfg.temperature,
                },
            }
            if schema is not None:
                payload["format"] = "json"
            response = await client.post("/api/generate", json=payload)
            response.raise_for_status()
            data = response.json()
            return str(data.get("response", "")).strip()

        if cfg.provider == "openai_compatible":
            api_key = cfg.resolved_api_key()
            if not api_key:
                raise ValueError(
                    f"Missing API key for openai_compatible provider (env={cfg.api_key_env!r})."
                )
            payload = {
                "model": cfg.model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": cfg.temperature,
            }
            if schema is not None:
                payload["response_format"] = {"type": "json_object"}
            response = await client.post(
                "/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            return str(data["choices"][0]["message"]["content"]).strip()

        if cfg.provider == "gemini":
            api_key = cfg.resolved_api_key()
            if not api_key:
                raise ValueError(
                    f"Missing API key for gemini provider (env={cfg.api_key_env!r})."
                )
            gen_cfg: dict[str, Any] = {"temperature": cfg.temperature}
            if schema is not None:
                gen_cfg["responseMimeType"] = "application/json"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": gen_cfg,
            }
            model_id = cfg.model.strip().removeprefix("models/")
            response = await client.post(
                f"/v1beta/models/{model_id}:generateContent",
                headers={"x-goog-api-key": api_key},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            return str(data["candidates"][0]["content"]["parts"][0]["text"]).strip()

        raise ValueError(f"Unsupported LLM provider: {cfg.provider!r}")

    async def generate(
        self,
        prompt: str,
        schema: type[ModelT] | None = None,
        *,
        allow_fallback: bool = True,
        fallback_factory: Callable[[], ModelT | None] | None = None,
        use_cache: bool = True,
        privacy_sensitive: bool = False,
    ) -> LLMResult[ModelT]:
        cache_key = self._make_cache_key(self.config, prompt, schema)
        if self._cache is not None and use_cache:
            cached = self._cache.get(cache_key)
            if isinstance(cached, dict) and "content" in cached:
                parsed_cached: ModelT | None = None
                if schema is not None and cached.get("parsed") is not None:
                    parsed_cached = schema.model_validate(cached["parsed"])
                return LLMResult(
                    content=str(cached["content"]),
                    model=str(cached.get("model", self.config.model)),
                    used_fallback=False,
                    parsed=parsed_cached,
                    error=None,
                    provider=str(cached.get("provider", self.config.provider)),
                    from_cache=True,
                )

        if privacy_sensitive and self.config.provider != "ollama":
            error_msg = (
                f"Privacy guard blocked sending privacy_sensitive prompt to cloud provider "
                f"'{self.config.provider}'."
            )
            if not allow_fallback:
                raise LLMRouterError(error_msg)
            blocked_fallback: ModelT | None = (
                fallback_factory() if fallback_factory is not None else None
            )
            return LLMResult(
                content="{}",
                model=self.config.model,
                used_fallback=True,
                parsed=blocked_fallback,
                error=error_msg,
                provider=self.config.provider,
                from_cache=False,
            )

        result, last_error = await self._invoke_with_retries(
            self.config, self._client, prompt, schema
        )

        # Voliteľný cloud fallback (nikdy pre privacy_sensitive prompty)
        cloud_cfg = self.config.cloud_fallback
        if (
            result is None
            and cloud_cfg is not None
            and not privacy_sensitive
            and (cloud_cfg.resolved_api_key() is not None or self._external_cloud_client)
        ):
            cloud_client = self._get_or_create_cloud_client(cloud_cfg)
            cloud_result, cloud_error = await self._invoke_with_retries(
                cloud_cfg, cloud_client, prompt, schema
            )
            if cloud_result is not None:
                result = cloud_result
            elif cloud_error is not None:
                last_error = cloud_error

        if result is not None:
            if self._cache is not None and use_cache:
                cache_payload: dict[str, Any] = {
                    "content": result.content,
                    "model": result.model,
                    "provider": result.provider,
                    "parsed": (
                        result.parsed.model_dump(mode="json")
                        if result.parsed is not None
                        else None
                    ),
                }
                self._cache.set(cache_key, cache_payload, ttl_sec=self._cache_ttl_sec)
            return result

        error_msg = (
            f"LLM provider '{self.config.provider}' unavailable after retries: "
            f"{redact_secrets_in_text(str(last_error))}"
        )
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
            provider=self.config.provider,
            from_cache=False,
        )

    @staticmethod
    def _parse_schema(raw_text: str, schema: type[ModelT]) -> ModelT:
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            lines = [line for line in cleaned.splitlines() if not line.startswith("```")]
            cleaned = "\n".join(lines).strip()
        return schema.model_validate_json(cleaned)
