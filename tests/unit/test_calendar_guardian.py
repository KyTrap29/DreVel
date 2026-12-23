from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agent_suite.agents.calendar_guardian import (
    ApprovalAlreadyUsedError,
    ApprovalExpiredError,
    ApprovalInvalidTokenError,
    ApprovalStore,
    CalendarGuardianAgent,
)
from agent_suite.contracts import CalendarWriteRequest, PriorityLevel
from agent_suite.contracts.calendar import InternalCalendarEvent


class FakeCalendarStorage:
    def __init__(self, events: list[InternalCalendarEvent]) -> None:
        self._events = events

    def list_events_in_range(self, start: datetime, end: datetime) -> list[InternalCalendarEvent]:
        return [ev for ev in self._events if ev.start < end and ev.end > start]


@pytest.mark.asyncio
async def test_high_conflict_proposes_move_and_persists_across_restart(tmp_path: Path) -> None:
    tz = timezone.utc
    start = datetime(2026, 5, 10, 9, 0, tzinfo=tz)
    end = datetime(2026, 5, 10, 11, 0, tzinfo=tz)

    secret_event = InternalCalendarEvent(
        event_id="ev-1",
        start=datetime(2026, 5, 10, 8, 30, tzinfo=tz),
        end=datetime(2026, 5, 10, 10, 0, tzinfo=tz),
        priority=PriorityLevel.HIGH,
        title="Ján Novák - onkológia",
        location="Poliklinika Košice",
    )

    db_path = tmp_path / "approvals.sqlite"
    storage = FakeCalendarStorage([secret_event])
    agent = CalendarGuardianAgent(storage, ApprovalStore(db_path))

    req = CalendarWriteRequest(
        title="Let do Viedne",
        start_at=start,
        end_at=end,
        priority=PriorityLevel.MEDIUM,
        location="BTS",
        notes="Spolucestujúci: Peter",
    )

    fb, approval = await agent.check_availability(req, eta_minutes=15)
    assert fb.is_busy is True
    assert fb.highest_conflict_priority == PriorityLevel.HIGH
    assert approval is not None
    assert approval.event_date == start.date()
    assert approval.proposed_new_start == secret_event.end

    token = agent.get_last_issued_token(approval.action_id)
    assert token is not None

    # Simulácia reštartu: nová inštancia agenta nad tým istým SQLite súborom
    restarted_agent = CalendarGuardianAgent(storage, ApprovalStore(db_path))
    applied = await restarted_agent.apply_approved_change(approval.action_id, token)
    assert applied.conflict_count == 1

    # Jednorazové použitie: druhý pokus musí zlyhať
    with pytest.raises(ApprovalAlreadyUsedError):
        await restarted_agent.apply_approved_change(approval.action_id, token)


@pytest.mark.asyncio
async def test_invalid_and_expired_token(tmp_path: Path) -> None:
    tz = timezone.utc
    ev = InternalCalendarEvent(
        event_id="ev-2",
        start=datetime(2026, 6, 1, 10, 0, tzinfo=tz),
        end=datetime(2026, 6, 1, 12, 0, tzinfo=tz),
        priority=PriorityLevel.CRITICAL,
        title="Tajná porada",
        location="Bratislava",
    )

    db_path = tmp_path / "approvals.sqlite"
    agent = CalendarGuardianAgent(
        FakeCalendarStorage([ev]),
        ApprovalStore(db_path, ttl_minutes=30),
    )

    req = CalendarWriteRequest(
        title="Výlet",
        start_at=datetime(2026, 6, 1, 10, 30, tzinfo=tz),
        end_at=datetime(2026, 6, 1, 11, 30, tzinfo=tz),
        priority=PriorityLevel.LOW,
    )

    _, approval = await agent.check_availability(req)
    assert approval is not None
    assert approval.proposed_new_start is None  # CRITICAL sa nenavrhuje presunúť

    token = agent.get_last_issued_token(approval.action_id)
    assert token is not None

    # 1. Najprv overíme nesprávny token pri platnom TTL (30 min)
    with pytest.raises(ApprovalInvalidTokenError):
        await agent.apply_approved_change(approval.action_id, "wrong-token")

    # 2. Až potom simulujeme expiráciu cez nový záznam s ttl_minutes=-1
    expired_store = ApprovalStore(db_path, ttl_minutes=-1)
    expired_agent = CalendarGuardianAgent(FakeCalendarStorage([ev]), expired_store)
    _, expired_approval = await expired_agent.check_availability(req)
    assert expired_approval is not None
    expired_token = expired_agent.get_last_issued_token(expired_approval.action_id)
    assert expired_token is not None

    with pytest.raises(ApprovalExpiredError):
        await expired_agent.apply_approved_change(expired_approval.action_id, expired_token)