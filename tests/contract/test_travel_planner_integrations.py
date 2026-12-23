from datetime import datetime, timezone
from pathlib import Path
import pytest

from agent_suite.agents.calendar_guardian.agent import CalendarGuardianAgent
from agent_suite.agents.calendar_guardian.approval_store import ApprovalStore
from agent_suite.agents.travel_planner.planner import TravelPlannerAgent
from agent_suite.contracts.calendar import InternalCalendarEvent
from agent_suite.contracts.enums import PriorityLevel


class InMemoryCalendarStorage:
    def __init__(self, events: list[InternalCalendarEvent]) -> None:
        self._events = events

    def list_events_in_range(self, start: datetime, end: datetime) -> list[InternalCalendarEvent]:
        return [e for e in self._events if e.start < end and e.end > start]


@pytest.mark.asyncio
async def test_real_calendar_guardian_privacy_boundary(tmp_path: Path) -> None:
    secret_title = "TAJNÝ LEKÁR V BRATISLAVE"
    secret_location = "Poliklinika X"
    event = InternalCalendarEvent(
        event_id="ev-1",
        start=datetime(2026, 8, 10, 9, 0, tzinfo=timezone.utc),
        end=datetime(2026, 8, 10, 11, 0, tzinfo=timezone.utc),
        priority=PriorityLevel.HIGH,
        title=secret_title,
        location=secret_location,
    )
    guardian = CalendarGuardianAgent(
        storage=InMemoryCalendarStorage([event]),
        approval_store=ApprovalStore(tmp_path / "approvals.sqlite"),
    )

    planner = TravelPlannerAgent(calendar_guardian=guardian)
    state = {
        "filters": {
            "origin": "Košice",
            "destination": "Lisabon",
            "start_date": "2026-08-10",
            "end_date": "2026-08-10",
        },
        "candidates": {
            "feeders": [{"mode": "train", "amount_eur": "30.00", "is_round_trip": True}],
            "main_transport": {"mode": "flight", "amount_eur": "150.00", "is_round_trip": True},
            "lodging_total": "200.00",
        },
    }

    out = await planner.plan_turn("Rezervuj let", state)

    assert out.calendar_free_busy is not None
    assert out.calendar_free_busy.is_busy is True
    assert secret_title not in out.reply
    assert secret_location not in out.reply
    assert secret_title not in out.model_dump_json()
    assert secret_location not in out.model_dump_json()