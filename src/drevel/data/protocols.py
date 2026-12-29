from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from drevel.contracts.calendar import InternalCalendarEvent

if TYPE_CHECKING:
    from drevel.data.routing import LegEstimateResult


@runtime_checkable
class CacheProtocol(Protocol):
    """Minimálny kontrakt kompatibilný priamo s `SQLiteTTLCache` z `drevel.core.cache`."""

    def get(self, key: str) -> Any | None: ...

    def set(self, key: str, value: Any, ttl_sec: int) -> None: ...


@runtime_checkable
class RoutingConnector(Protocol):
    async def estimate_leg(
        self,
        origin: str,
        destination: str,
        round_trip: bool,
        nights: int,
    ) -> LegEstimateResult:
        """Vráti obalový objekt s `LegCost` a extra ETA/routing dátami."""
        ...


@runtime_checkable
class AdvisoryConnector(Protocol):
    async def get_safety_status(self, destination: str) -> dict: ...


@runtime_checkable
class CalendarStorage(Protocol):
    def list_events_in_range(
        self,
        start: datetime,
        end: datetime,
    ) -> list[InternalCalendarEvent]: ...


@runtime_checkable
class WritableCalendarStorage(CalendarStorage, Protocol):
    """Rozšírenie CalendarStorage o reálny zápis a presun udalostí (používa iba Agent 3)."""

    def upsert_event(self, event: InternalCalendarEvent) -> None: ...

    def reschedule_event(
        self,
        event_id: str,
        new_start: datetime,
        new_end: datetime,
    ) -> bool: ...
