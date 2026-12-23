from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from agent_suite.contracts import (
    LegCost,
    PrivacyFreeBusyResponse,
    ReviewAnalysisReport,
)
from agent_suite.core.cache import SQLiteTTLCache
from agent_suite.core.llm_router import LLMRouter, LLMRouterConfig, LLMRouterError


@pytest.mark.asyncio
async def test_llm_router_fallback_on_ollama_outage_with_schema() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:11434"
    ) as client:
        router = LLMRouter(
            config=LLMRouterConfig(max_retries=1, retry_backoff_sec=0.01),
            client=client,
        )
        result = await router.generate(
            "Summarize flight options", schema=LegCost, allow_fallback=True
        )

    assert result.used_fallback is True
    assert result.content == "{}"
    assert result.parsed is None
    assert result.model == "llama3.2:3b"
    assert result.error is not None


@pytest.mark.asyncio
async def test_llm_router_raises_when_fallback_disabled() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("Read timeout")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:11434"
    ) as client:
        router = LLMRouter(
            config=LLMRouterConfig(max_retries=0, retry_backoff_sec=0.0),
            client=client,
        )
        with pytest.raises(LLMRouterError):
            await router.generate(
                "Check reviews",
                schema=ReviewAnalysisReport,
                allow_fallback=False,
            )


@pytest.mark.asyncio
async def test_llm_router_parses_valid_json_schema() -> None:
    sample = PrivacyFreeBusyResponse(
        window_start=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        is_busy=False,
        highest_conflict_priority=None,
        conflict_count=0,
    )

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"response": sample.model_dump_json()})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:11434"
    ) as client:
        router = LLMRouter(client=client)
        result = await router.generate("Check free/busy", schema=PrivacyFreeBusyResponse)

    assert result.used_fallback is False
    assert isinstance(result.parsed, PrivacyFreeBusyResponse)
    assert result.parsed.is_busy is False
    assert result.parsed.conflict_count == 0


def test_sqlite_cache_pydantic_ttl_and_snapshot_export(tmp_path: Path) -> None:
    cache = SQLiteTTLCache(tmp_path / "cache.sqlite")
    leg = LegCost(
        mode="flight",
        amount_eur=89.5,
        is_total_for_party=True,
        is_round_trip=True,
        provider="Ryanair",
        is_estimated=False,
    )

    cache.set("leg:1", leg, ttl_sec=2)
    loaded = cache.get("leg:1")
    assert isinstance(loaded, dict)
    assert LegCost.model_validate(loaded) == leg

    snapshot = cache.export_snapshot(tmp_path / "gdrive_backup")
    assert snapshot.exists()
    assert snapshot.stat().st_size > 0

    time.sleep(2.1)
    assert cache.get("leg:1") is None


def test_sqlite_cache_rejects_non_json_pickle_like_object(tmp_path: Path) -> None:
    cache = SQLiteTTLCache(tmp_path / "cache.sqlite")

    class CustomObj:
        pass

    with pytest.raises(TypeError):
        cache.set("bad", CustomObj(), ttl_sec=10)