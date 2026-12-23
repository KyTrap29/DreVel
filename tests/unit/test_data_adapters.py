from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from agent_suite.contracts.enums import PriorityLevel, TransportMode
from agent_suite.data import (
    CalDavCalendarStorage,
    FixtureCalendarStorage,
    GoogleCalendarStorage,
    IcsCalendarStorage,
    OfflineAdvisoryConnector,
    OfflineRoutingConnector,
)

FIXTURES = Path("tests/fixtures")


def test_ics_calendar_storage_filters_range() -> None:
    storage = IcsCalendarStorage(FIXTURES / "sample_calendar.ics")
    events = storage.list_events_in_range(
        datetime(2026, 5, 1, tzinfo=timezone.utc),
        datetime(2026, 5, 31, tzinfo=timezone.utc),
    )
    assert len(events) == 1
    assert events[0].event_id == "exam-001"
    assert events[0].priority == PriorityLevel.CRITICAL

    empty = storage.list_events_in_range(
        datetime(2026, 6, 1, tzinfo=timezone.utc),
        datetime(2026, 6, 30, tzinfo=timezone.utc),
    )
    assert empty == []


def test_fixture_and_skeleton_calendar_fallbacks() -> None:
    fixture_storage = FixtureCalendarStorage(FIXTURES / "calendar_fixtures.json")
    caldav = CalDavCalendarStorage("https://example.invalid/caldav", fallback=fixture_storage)
    gcal = GoogleCalendarStorage("primary", fallback=fixture_storage)

    start = datetime(2026, 5, 1, tzinfo=timezone.utc)
    end = datetime(2026, 5, 31, tzinfo=timezone.utc)

    assert len(caldav.list_events_in_range(start, end)) == 1
    assert len(gcal.list_events_in_range(start, end)) == 1


def test_offline_routing_fixture_and_fallback() -> None:
    connector = OfflineRoutingConnector(FIXTURES / "routing_fixtures.json")

    known = asyncio.run(connector.estimate_leg("KSC", "VIE", round_trip=True, nights=3))
    assert known.cost.mode == TransportMode.BUS
    assert known.cost.amount_eur == Decimal("95.00")
    assert known.eta_minutes == 360

    one_way = asyncio.run(connector.estimate_leg("KSC", "VIE", round_trip=False, nights=3))
    assert one_way.cost.amount_eur == Decimal("47.50")
    assert one_way.cost.is_round_trip is False

    unknown = asyncio.run(connector.estimate_leg("KSC", "ZZZ", round_trip=True, nights=2))
    assert unknown.cost.provider == "offline-fallback"
    assert unknown.cost.is_estimated is True


def test_offline_advisory_fixture_and_fallback() -> None:
    connector = OfflineAdvisoryConnector(FIXTURES / "advisory_fixtures.json")

    known = asyncio.run(connector.get_safety_status("Vienna"))
    assert known["fallback"] is False
    assert known["level"] == "low"

    unknown = asyncio.run(connector.get_safety_status("Atlantis"))
    assert unknown["fallback"] is True
    assert unknown["level"] == "unknown"