from __future__ import annotations

import json
from pathlib import Path

from agent_suite.data.protocols import CacheProtocol


class OfflineAdvisoryConnector:
    """Offline adaptér pre cestovné odporúčania a bezpečnosť destinácie."""

    def __init__(
        self,
        fixtures_path: Path,
        cache: CacheProtocol | None = None,
        cache_ttl_seconds: int = 86400,
    ) -> None:
        self._fixtures_path = fixtures_path
        self._cache = cache
        self._cache_ttl_seconds = cache_ttl_seconds
        self._fixtures = self._load_fixtures()

    def _load_fixtures(self) -> dict[str, dict]:
        if not self._fixtures_path.exists():
            return {}
        data = json.loads(self._fixtures_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}

    async def get_safety_status(self, destination: str) -> dict:
        norm = destination.strip().lower()
        cache_key = f"advisory:{norm}"
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if isinstance(cached, dict):
                return cached

        for key, value in self._fixtures.items():
            if key.strip().lower() == norm and isinstance(value, dict):
                result = {
                    "destination": destination,
                    "source": "offline-fixture",
                    "fallback": False,
                    **value,
                }
                if self._cache is not None:
                    self._cache.set(cache_key, result, ttl_sec=self._cache_ttl_seconds)
                return result

        fallback = {
            "destination": destination,
            "level": "unknown",
            "summary": "Offline fallback: pre destináciu nie je k dispozícii fixtúra.",
            "source": "offline-fallback",
            "fallback": True,
        }
        return fallback