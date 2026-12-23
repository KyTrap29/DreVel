from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agent_suite.agents.calendar_guardian import ApprovalStore, CalendarGuardianAgent
from agent_suite.contracts import CalendarWriteRequest, PriorityLevel
from agent_suite.contracts.calendar import InternalCalendarEvent


class StubStorage:
    def __init__(self, events: list[InternalCalendarEvent]) -> None:
        self._events = events

    def list_events_in_range(self, start: datetime, end: datetime) -> list[InternalCalendarEvent]:
        return self._events


@pytest.mark.asyncio
async def test_no_pii_in_response_approval_or_sqlite(tmp_path: Path) -> None:
    tz = timezone.utc
    pii_title = "Mária Kováčová - kardiológia"
    pii_location = "Ulica Slobody 42, Košice"

    ev = InternalCalendarEvent(
        event_id="ev-pii",
        start=datetime(2026, 7, 15, 14, 0, tzinfo=tz),
        end=datetime(2026, 7, 15, 15, 0, tzinfo=tz),
        priority=PriorityLevel.MEDIUM,
        title=pii_title,
        location=pii_location,
    )

    db_path = tmp_path / "approvals.sqlite"
    agent = CalendarGuardianAgent(StubStorage([ev]), ApprovalStore(db_path))

    req = CalendarWriteRequest(
        title="Rezervácia hotela",
        start_at=datetime(2026, 7, 15, 14, 0, tzinfo=tz),
        end_at=datetime(2026, 7, 15, 16, 0, tzinfo=tz),
        priority=PriorityLevel.HIGH,
        location="Viedeň",
        notes="Telefón +421900111222",
    )

    fb, approval = await agent.check_availability(req)
    assert approval is not None

    serialized = f"{fb.model_dump_json()} {approval.model_dump_json()}"
    for forbidden in (pii_title, pii_location, "Mária", "Kováčová", "421900111222"):
        assert forbidden not in serialized

    # Dátum akcie musí byť prítomný
    assert approval.event_date.isoformat() == "2026-07-15"

    # V SQLite nesmie byť uložený raw token ani PII z udalosti
    token = agent.get_last_issued_token(approval.action_id)
    assert token is not None
    raw_db_bytes = db_path.read_bytes()
    assert token.encode("utf-8") not in raw_db_bytes
    assert pii_title.encode("utf-8") not in raw_db_bytes
    assert pii_location.encode("utf-8") not in raw_db_bytes

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT status, token_hash FROM pending_approvals WHERE action_id = ?",
        (approval.action_id,),
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == "pending"
    assert len(row[1]) == 64