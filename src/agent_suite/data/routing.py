from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from agent_suite.contracts.enums import TransportMode
from agent_suite.contracts.travel import LegCost
from agent_suite.data.protocols import CacheProtocol


@dataclass(frozen=True)
class LegEstimateResult:
    """Obalový objekt adaptéra: drží kontrakt LegCost + dodatočné ETA/trasa údaje."""

    cost: LegCost
    origin: str
    destination: str
    nights: int
    eta_minutes: int | None = None
    transfer_notes: tuple[str, ...] = ()


class OfflineRoutingConnector:
    """Offline routing adaptér čítajúci fixtúry s bezpečným fallbackom."""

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

    async def estimate_leg(
        self,
        origin: str,
        destination: str,
        round_trip: bool,
        nights: int,
    ) -> LegEstimateResult:
        key = f"routing:{origin.lower()}->{destination.lower()}:rt={round_trip}:n={nights}"
        if self._cache is not None:
            cached = self._cache.get(key)
            if isinstance(cached, LegEstimateResult):
                return cached

        route_key = f"{origin.strip().upper()}->{destination.strip().upper()}"
        entry = self._fixtures.get(route_key)

        if entry is None:
            fallback_cost = LegCost(
                mode=TransportMode.OTHER,
                amount_eur=Decimal("0.00"),
                is_total_for_party=True,
                is_round_trip=round_trip,
                provider="offline-fallback",
                is_estimated=True,
            )
            result = LegEstimateResult(
                cost=fallback_cost,
                origin=origin,
                destination=destination,
                nights=nights,
                eta_minutes=None,
                transfer_notes=("Chýba fixtúra pre trasu; použitý bezpečný fallback.",),
            )
        else:
            mode_raw = str(entry.get("mode", "OTHER")).upper()
            mode = TransportMode[mode_raw] if mode_raw in TransportMode.__members__ else TransportMode.OTHER
            base_amount = Decimal(str(entry.get("amount_eur", "0.00")))
            amount = base_amount if round_trip else (base_amount / Decimal("2")).quantize(Decimal("0.01"))

            cost = LegCost(
                mode=mode,
                amount_eur=amount,
                is_total_for_party=bool(entry.get("is_total_for_party", True)),
                is_round_trip=round_trip,
                provider=entry.get("provider"),
                is_estimated=bool(entry.get("is_estimated", True)),
            )
            notes = tuple(str(x) for x in entry.get("transfer_notes", []))
            eta = entry.get("eta_minutes")
            result = LegEstimateResult(
                cost=cost,
                origin=origin,
                destination=destination,
                nights=nights,
                eta_minutes=int(eta) if eta is not None else None,
                transfer_notes=notes,
            )

        if self._cache is not None:
            self._cache.set(key, result, ttl_sec=self._cache_ttl_seconds)
        return result